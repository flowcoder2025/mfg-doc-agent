"""Extractors: page images in, extraction result out.

Contract (plan 5.1): ``Extractor.extract(pages: list[bytes], opts: ExtractOptions)
-> ExtractOutcome``. An extractor receives the page image bytes and the options
only: no file names, paths, document IDs or database connections.
``tools/repo_rules/extract_surface.py`` checks the parts of this that can be
decided without running a job (the signature, the shape of ``ExtractOptions``,
identity words in names, imports); the job tests (T-JOB 6) check what actually
arrives.

Implemented in a later work item.
"""
