"""The MLX runner of the local extractor (docs/local.md): the only module that imports
``mlx``, ``mlx_vlm``, ``transformers``, ``llguidance`` or ``huggingface_hub``
(``tools/repo_rules/extract_call_sites.py``, C3).

The packages come with the ``local`` extra, on Apple silicon only. They are imported
inside ``MlxRunner.load``, so this module imports everywhere, and the checks a
configuration is made with (``check_installed``, ``snapshot_folder``,
``check_quantization``) read package metadata and files alone.

* Offline: before the first import ``load`` sets ``OFFLINE_ENV`` in this process, and the
  weights are loaded from the folder of one snapshot, never by name.
* Greedy: ``temperature=0.0`` is passed explicitly, because the weights'
  ``generation_config.json`` asks for sampling.
* The answer's shape is forced by a grammar made from the schema (``mlx_vlm.structured``
  with llguidance), a new one for every generation.
* The inputs are prepared here with the model's own processor and handed to
  ``stream_generate`` ready made: its own preparation drops ``max_soft_tokens`` (the
  number of image tokens) without an error and reads every page at the default of 280.
* Before every generation the number of image tokens is checked (``checked_images``)
  against what the configuration asks for; a difference is an exception, so a
  configuration ID never names a setting the model did not get.
* The images stay in memory; no file is written.
"""

import importlib
import importlib.metadata
import io
import itertools
import json
import math
import os
import re
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from types import SimpleNamespace

from PIL import Image
from pydantic import JsonValue

from mda.extract.images import SentImage
from mda.extract.local import Generated, ImageUse, Role, StopReason, Turn
from mda.pages import IMAGE_FORMATS, JPEG_FORMATS, turned

RUNNER = "mlx-vlm"
RUNNER_PACKAGES = ("mlx-vlm", "mlx", "transformers", "llguidance")
MODEL_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*/[A-Za-z0-9][A-Za-z0-9._-]*", re.ASCII)
OFFLINE_ENV = {
    "HF_HUB_OFFLINE": "1",
    "HF_HUB_DISABLE_TELEMETRY": "1",
    "HF_HUB_DISABLE_IMPLICIT_TOKEN": "1",
}
WEIGHT_INDEX = "model.safetensors.index.json"
INSTALL_HINT = "install them with: uv sync --locked --extra local (Apple silicon only)"


class RunnerUnavailable(ValueError):
    """The runner cannot be used as configured: a package, its version or the weights."""


class ImageTokenMismatch(RuntimeError):
    """The prepared inputs do not hold the image tokens the configuration asks for."""


# --- checks that import none of the packages -------------------------------------------


def check_installed(versions: Mapping[str, str]) -> None:
    """Every package of ``versions`` is installed at that version."""
    problems: list[str] = []
    for name, wanted in versions.items():
        try:
            installed = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            problems.append(f"{name} is not installed")
            continue
        if installed != wanted:
            problems.append(f"{name} {wanted} is not the installed {installed}")
    if problems:
        raise RunnerUnavailable(f"runner_versions: {'; '.join(problems)}; {INSTALL_HINT}")


def hub_cache(environ: Mapping[str, str]) -> Path:
    """The Hugging Face cache folder: ``HF_HUB_CACHE``, else ``HF_HOME/hub``, else the
    library's default place."""
    if environ.get("HF_HUB_CACHE"):
        return Path(environ["HF_HUB_CACHE"]).expanduser()
    if environ.get("HF_HOME"):
        return Path(environ["HF_HOME"]).expanduser() / "hub"
    base = environ.get("XDG_CACHE_HOME") or "~/.cache"
    return Path(base).expanduser() / "huggingface" / "hub"


def missing_weight_files(folder: Path) -> list[str]:
    """The weight files a snapshot lacks: every file its index names, or, without an index,
    any ``*.safetensors`` but one whose name ends in ``consolidated.safetensors``, which
    mlx-vlm 0.8.0 does not load, or starts with a dot, which it does not see. A broken link
    counts as missing (mlx-vlm leaves out a missing file without saying so and fails
    later)."""
    index = folder / WEIGHT_INDEX
    if not index.is_symlink() and not index.exists():
        found = any(
            path.is_file()
            and not path.name.startswith(".")
            and not path.name.endswith("consolidated.safetensors")
            for path in folder.glob("*.safetensors")
        )
        return [] if found else ["*.safetensors"]
    try:
        content = json.loads(index.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return [WEIGHT_INDEX]
    named = content.get("weight_map") if isinstance(content, dict) else None
    if not isinstance(named, dict) or not named:
        return [WEIGHT_INDEX]
    return sorted({str(name) for name in named.values() if not (folder / str(name)).is_file()})


def snapshot_folder(model_id: str, revision: str, environ: Mapping[str, str] | None = None) -> Path:
    """The folder of the downloaded snapshot ``revision`` of ``model_id``, refused when it
    holds a Python file at any depth or when weight files are missing."""
    if MODEL_ID_RE.fullmatch(model_id) is None:
        raise RunnerUnavailable(f"model_id {model_id!r} is not <organisation>/<name>")
    cache = hub_cache(os.environ if environ is None else environ)
    folder = cache / f"models--{model_id.replace('/', '--')}" / "snapshots" / revision
    download = f"download them with: uv run --locked hf download {model_id} --revision {revision}"
    if not folder.is_dir():
        raise RunnerUnavailable(
            f"the weights {model_id} at {revision} are not in {cache}; {download}"
        )
    # mlx-vlm 0.8.0 loads with trust_remote_code on: a Python file here could be run.
    code = sorted(
        path.relative_to(folder).as_posix()
        for path in folder.rglob("*")
        if path.suffix.lower() == ".py"
    )
    if code:
        raise RunnerUnavailable(f"the weights' folder holds Python code: {', '.join(code)}")
    missing = missing_weight_files(folder)
    if missing:
        raise RunnerUnavailable(
            f"the weights {model_id} at {revision} are not complete, missing:"
            f" {', '.join(missing)}; {download}"
        )
    return folder


def check_quantization(folder: Path, quantization: Mapping[str, JsonValue]) -> None:
    """The snapshot's ``config.json`` names exactly this quantization."""
    try:
        content = json.loads((folder / "config.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise RunnerUnavailable(
            f"the weights' config.json cannot be read: {type(error).__name__}"
        ) from error
    found = content.get("quantization") if isinstance(content, dict) else None
    if found != dict(quantization):
        raise RunnerUnavailable(
            f"quantization {json.dumps(dict(quantization), sort_keys=True)} is not the"
            f" weights' {json.dumps(found, sort_keys=True)}"
        )


# --- pieces of a generation ------------------------------------------------------------


def without_end_markers(text: str, markers: Sequence[str]) -> str:
    """``text`` without the end-of-turn markers at its end. Nothing else is changed."""
    found = True
    while found:
        found = False
        for marker in markers:
            if marker and text.endswith(marker):
                text = text.removesuffix(marker)
                found = True
    return text


def as_plain_text(text: str, specials: Sequence[str]) -> str:
    """``text`` with the ``<`` of every special token of the model written as the JSON
    escape ``\\u003c``. An answer is put back into the next input, and it can quote
    anything printed on the page: spelled out, ``<turn|>`` would end the turn. Inside a
    JSON string the escape means the same character."""
    for token in specials:
        if token.startswith("<"):
            text = text.replace(token, "\\u003c" + token[1:])
    return text


def messages_for(turns: Sequence[Turn], image_count: int) -> list[dict[str, JsonValue]]:
    """The chat messages, the images named in the first user turn before its text (given
    as a count only, ``apply_chat_template`` would put them in the last user turn)."""
    messages: list[dict[str, JsonValue]] = []
    placed = False
    for turn in turns:
        content: list[JsonValue] = []
        if turn.role is Role.USER and not placed:
            content.extend({"type": "image"} for _ in range(image_count))
            placed = True
        content.append({"type": "text", "text": turn.text})
        messages.append({"role": turn.role.value, "content": content})
    return messages


def expected_grid(size: tuple[int, int], image_tokens: int, patch: int) -> tuple[int, int]:
    """The (columns, rows) of patches an image of ``size`` (width, height) gets: the
    largest grid with its aspect ratio of at most ``image_tokens`` patches. Worked out
    here with the rule (and the floating point steps) of mlx-vlm 0.8.0,
    ``models/gemma4/processing_gemma4.py``, ``get_aspect_ratio_preserving_size``."""
    width, height = size
    factor = math.sqrt(image_tokens * patch * patch / (height * width))
    columns = math.floor(factor * width / patch)
    rows = math.floor(factor * height / patch)
    if rows == 0:
        return min(width // height, image_tokens), 1
    if columns == 0:
        return 1, min(height // width, image_tokens)
    return columns, rows


def checked_images(
    sizes: Sequence[tuple[int, int]],
    positions: Sequence[Sequence[Sequence[int]]],
    input_ids: Sequence[int],
    image_token_id: int,
    image_tokens: int,
    patch: int,
) -> tuple[ImageUse, ...]:
    """What goes into the model for each image, once three things agree: the patches
    prepared for it (``positions``, (column, row); a padding position is negative), its
    run of image tokens in ``input_ids``, and ``expected_grid`` for ``image_tokens``.
    One patch is one image token. Raises ``ImageTokenMismatch``."""
    runs = [
        len(list(group))
        for is_image, group in itertools.groupby(input_ids, lambda i: i == image_token_id)
        if is_image
    ]
    if not len(sizes) == len(positions) == len(runs):
        raise ImageTokenMismatch(
            f"{len(sizes)} images, {len(positions)} prepared, {len(runs)} runs of image tokens"
        )
    used: list[ImageUse] = []
    for size, cells, run in zip(sizes, positions, runs, strict=True):
        kept = [(x, y) for x, y in cells if x >= 0 and y >= 0]
        columns = max((x for x, _ in kept), default=-1) + 1
        rows = max((y for _, y in kept), default=-1) + 1
        wanted = expected_grid(size, image_tokens, patch)
        if (columns, rows) != wanted or not len(kept) == run == columns * rows:
            raise ImageTokenMismatch(
                f"image {size[0]} x {size[1]} with image_tokens {image_tokens}: expected"
                f" {wanted[0]} x {wanted[1]} patches, prepared {columns} x {rows}"
                f" ({len(kept)}), {run} image tokens in the input"
            )
        used.append(ImageUse(received=size, used=(columns * patch, rows * patch), tokens=run))
    return tuple(used)


def opened(image: SentImage) -> Image.Image:
    """The page in memory, a JPEG turned as its EXIF orientation says."""
    with Image.open(io.BytesIO(image.data), formats=IMAGE_FORMATS) as page:
        return (turned(page) if page.format in JPEG_FORMATS else page).convert("RGB")


def prepared(
    parts: SimpleNamespace,
    turns: Sequence[Turn],
    images: Sequence[SentImage],
    image_tokens: int,
) -> SimpleNamespace:
    """The inputs of one generation, made by calling the processor directly: ``prompt``,
    ``inputs`` (every array the processor returns, by name), ``input_tokens`` and the
    checked ``images``."""
    processor, config = parts.processor, parts.model.config
    specials = [str(token) for token in processor.tokenizer.all_special_tokens]
    plain = [Turn(turn.role, as_plain_text(turn.text, specials)) for turn in turns]
    prompt = parts.prompts.apply_chat_template(
        processor,
        config,
        messages_for(plain, len(images)),
        num_images=len(images),
        enable_thinking=False,
    )
    pages = [opened(image) for image in images]
    # The padding and the special tokens are those of mlx_vlm.utils.prepare_inputs.
    inputs = dict(
        processor(
            images=pages,
            text=[prompt],
            add_special_tokens=parts.utils.should_add_special_tokens(config.model_type, processor),
            padding=True,
            padding_side="left",
            return_tensors="mlx",
            max_soft_tokens=image_tokens,
        )
    )
    (ids,) = inputs["input_ids"].tolist()
    used = checked_images(
        [page.size for page in pages],
        inputs["image_position_ids"].tolist(),
        ids,
        int(config.image_token_id),
        image_tokens,
        int(processor.image_processor.model_patch_size),
    )
    return SimpleNamespace(prompt=prompt, inputs=inputs, input_tokens=len(ids), images=used)


class MlxRunner:
    """``mda.extract.local.ModelRunner`` on mlx-vlm. ``schema`` is the output schema with
    its properties in the order the model should write them."""

    def __init__(
        self,
        model_id: str,
        folder: Path,
        schema: Mapping[str, object],
        max_tokens: int,
        image_tokens: int,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.model_id = model_id
        self._folder = folder
        self._schema = dict(schema)
        self._max_tokens = max_tokens
        self._image_tokens = image_tokens
        self._clock = clock
        self._parts: SimpleNamespace | None = None

    def load(self) -> None:
        if self._parts is not None:
            return
        os.environ.update(OFFLINE_ENV)
        hub = importlib.import_module("huggingface_hub.constants")
        if not hub.HF_HUB_OFFLINE:
            # The flag is read when the package is first imported.
            raise RuntimeError("huggingface_hub was imported before it was set offline")
        utils = importlib.import_module("mlx_vlm.utils")
        model, processor = utils.load(str(self._folder))
        self._parts = SimpleNamespace(
            core=importlib.import_module("mlx.core"),
            utils=utils,
            prompts=importlib.import_module("mlx_vlm.prompt_utils"),
            structured=importlib.import_module("mlx_vlm.structured"),
            generate=importlib.import_module("mlx_vlm.generate"),
            model=model,
            processor=processor,
        )

    def generate(
        self, turns: Sequence[Turn], images: Sequence[SentImage], deadline: float
    ) -> Generated:
        parts = self._parts
        if parts is None:
            raise RuntimeError("the model is not loaded")
        start = self._clock()
        model, processor = parts.model, parts.processor
        tokenizer = processor.tokenizer
        parts.core.reset_peak_memory()

        ready = prepared(parts, turns, images, self._image_tokens)
        inputs = dict(ready.inputs)

        tokenizer.stopping_criteria.reset(model.config.eos_token_id)
        grammar = parts.structured.build_json_schema_logits_processor(tokenizer, self._schema)
        stream = parts.generate.stream_generate(
            model,
            processor,
            ready.prompt,
            input_ids=inputs.pop("input_ids"),
            pixel_values=inputs.pop("pixel_values"),
            mask=inputs.pop("attention_mask"),
            max_tokens=self._max_tokens,
            temperature=0.0,
            logits_processors=[grammar],
            **inputs,
        )
        pieces: list[str] = []
        output_tokens = 0
        stop: StopReason | None = None
        try:
            for item in stream:
                pieces.append(str(item.text))
                output_tokens = int(item.generation_tokens)
                if item.finish_reason is not None:
                    stop = StopReason(item.finish_reason)
                elif self._clock() > deadline:
                    stop = StopReason.DEADLINE
                    break
        finally:
            # Ends the generation (it holds the wired memory limit) also after a break.
            stream.close()
        if stop is None:
            raise RuntimeError("the generation ended without a reason")
        peak = int(parts.core.get_peak_memory())
        parts.core.clear_cache()
        ends = [str(tokenizer.decode([i])) for i in tokenizer.stopping_criteria.eos_token_ids]
        return Generated(
            text=without_end_markers("".join(pieces), ends),
            stop=stop,
            input_tokens=ready.input_tokens,
            output_tokens=output_tokens,
            seconds=round(self._clock() - start, 3),
            peak_memory_bytes=peak,
            images=ready.images,
        )
