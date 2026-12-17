# ModelScope envelope fixtures

Captured from the live public API on 2026-12-15 with no credentials:

- GET https://modelscope.cn/openapi/v1/models?page_number=1&page_size=2&search=Qwen2-0.5B
- GET https://modelscope.cn/openapi/v1/models/Qwen/Qwen2-0.5B
- GET https://modelscope.cn/api/v1/models/Qwen/Qwen2-0.5B/repo/files?Revision=master&Recursive=true

Tests assert our envelopes against these (key-set inclusion and the exact
field set we emit). They exist so CI never touches the network and so a
wire-format change in MS surfaces as a test failure here, not as a mystery
on an air-gapped host.

Refresh by re-running the three curls and diffing; if MS adds fields, our
subset assertions stay valid; if MS renames or removes a field, update the
adapter and this note.
