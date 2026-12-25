## Form of the answer

Return one JSON object on one line, with nothing before it and nothing after it. It must fit the JSON Schema below. Write the keys of every object in the order in which the schema lists them under `properties`, and write every key, also when its value is null.

For each field, decide `status` first. The other three keys follow from it:

- `read`: `value` and `evidence_text` hold text (never an empty string), and `page` holds the page number.
- `absent`: `value`, `evidence_text` and `page` are null.
- `unreadable`: `value` and `evidence_text` are null, and `page` holds the page number.

Page numbers start at 1 and never go above the number of images.

JSON Schema:

{{SCHEMA}}
