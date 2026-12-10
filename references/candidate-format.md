# Candidate file format

Write ONE JSON file: an object whose keys are the page routes you were given and whose values are arrays of candidates.
Each candidate describes ONE situation to try on that page. A renderer will replay the recorded API responses
(see seeds.json for each page), apply your change, render the real frontend, and check whether the page differs
from the normal case. Candidates that change nothing are discarded, so only propose situations you believe make
the page look different to a user.

Every candidate: { "id": "short-unique-name", "why": "one sentence: which source lines make you expect a different page" , ...one change..., "actions": [...] (optional) }

The change is ONE of:
- "endpoint": "GET /path", "pending": true                  -> that request never returns
- "endpoint": "GET /path", "abort": true                    -> that request fails without any response (network error)
- "endpoint": "GET /path", "status": 500                    -> HTTP error status (any code), optional "statusBody": {...}
- "endpoint": "GET /path", "set": [{"path": "data.list.0.status", "value": 2}]   -> start from the recorded body, set fields (dot paths, numeric index for arrays). A field that the recorded body does not have may be added when the object it belongs to exists; such candidates are flagged for human review, so add a field only when the code you were shown reads it
- "endpoint": "GET /path", "body": {...}                    -> replace the whole response body
- "rowField": {"field": "status", "value": "draft"}         -> set that field on the first row of whichever recorded list has it
- no change at all, only "actions"                          -> a state reached purely by interaction

"endpoint" must be one of the requests listed in that page's seeds.json (method + path; a path suffix is enough).

"actions" run after the page has loaded, in order: {"click": "<playwright selector>"} , {"fill": ["<selector>", "text"]}, {"hover": "<selector>"}, {"upload": ["<selector of the file input>", {"name": "users.xlsx", "text": "file content"}]}.

Requests that only an interaction sends (saving a form, deleting a row, opening a detail) are NOT in seeds.json. By default they
go to the project's own dev server and get whatever it answers. To decide the answer yourself, add to the candidate:
  "respond": [{"endpoint": "POST /api/v1/users", "status": 200, "body": {"code": "00000", "data": null, "msg": "ok"}}]
(method + path, a path prefix is enough; one entry per request; "status" defaults to 200). Copy the envelope (code / data / msg ...)
from a recorded response of the same project so that the request wrapper accepts it. "respond" can be combined with ONE change
above and with actions, or be used with actions only. Add `"exact": true` to an entry to answer only requests whose whole path
matches the pattern (`{}` stands for one path segment); without it a path prefix is enough.
Prefer text selectors such as "text=新增" or "button:has-text('Search')" or CSS selectors visible in the template.

Do not include: loading / HTTP 500 / HTTP 403 / empty-list for each endpoint — those four are always tried automatically.
You may include them only when combined with something else (e.g. an action, or a business error code inside a 200 body).

## Optional: arrival assertion

A candidate may carry `"expect"`, a statement about what the user sees once the candidate has been applied. It is checked on the rendered page (visible text and visible elements only) and reported per candidate. Keys (all given keys must hold):

- `"textContains": "No data"` — this text is visible on the page
- `"textMissing": "Loading"` — this text is not visible
- `"selectorExists": ".el-dialog"` — a visible element matches
- `"selectorText": {"selector": ".el-dialog__title", "contains": "Edit"}` — a visible matching element contains the text

State something that is true only in this state. Never assert that the page merely exists.

## Optional: API contract excerpts

A page folder may contain `contract.json` next to `seeds.json`. When the prompt names it, read it together with the recorded responses. It maps each recorded endpoint (`"GET /path"`) to:

- `found`: whether the backend's API contract mentions this endpoint. `false` means the contract has nothing on it: work from the recorded response alone.
- `excerpts`: the part of the contract that describes the endpoint (`file`, `line`, `text`). The form depends on the project: OpenAPI, a schema file with request/response decorators, or protobuf.
- `definitions`: the definitions the excerpt refers to (`name`, `file`, `line`, `text`).

How to use it:

- The recorded response shows one example. The contract shows what else the endpoint may return: other values of an enum, fields that may be missing or null, error status codes and their bodies. Use these when a target's condition depends on a value the recorded response does not contain.
- Response bodies you write must still have the shape of the recorded response. The contract may be out of date or describe a different wrapper; where the two disagree, follow the recorded response and say so in `why`.
- Do not invent fields or status codes that appear in neither the recorded response nor the contract.
- When a candidate relies on the contract, say which part in `why` (for example: `contract: status enum has value 2`).
