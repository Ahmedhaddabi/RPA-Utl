# UiPath Orchestrator API client

This project authenticates a confidential UiPath external application with the
OAuth 2.0 client-credentials flow and makes GET requests to Orchestrator.

## Correct UiPath external-application setup

Create the application under **Admin > External Applications** with:

- **Application type:** Confidential application
- **Scope type:** Application scopes only
- **Authentication flow:** OAuth 2.0 client credentials
- **User scopes:** None
- **Redirect URL:** Leave empty. It is optional for application-only scopes and
  is not used by this program. If the UI insists on one, use
  `https://cloud.uipath.com`.

For a read-only utilization report, select the Orchestrator application scopes
available in your tenant for viewing jobs, machines, robots, folders, and
execution/process information. UiPath has used both resource-style names and
fine-grained `Read`/`View` variants across releases, so select the read-only
variants displayed by your External Applications screen; do not grant
start/create/edit/delete permissions just for reporting.

### Permission model used by this project

This project defaults to `UIPATH_SCOPE=OR.Default`. `OR.Default` is a special
value requested at the token endpoint; it is **not** a scope checkbox to add in
the External Applications UI. With this model, assign the external application
an Orchestrator tenant/folder role containing the required View permissions.

Alternatively, set `UIPATH_SCOPE` to the exact, space-separated explicit scopes
granted to the application, for example the Jobs and Machines read/view scopes
shown by your tenant. Explicit `OR.*` scopes require `UIPATH_FOLDER_KEY` for
folder-routed API calls. Do not combine explicit scopes with `OR.Default` unless
you intentionally want explicit-scope routing.

For modern-folder calls, set the folder GUID as `UIPATH_FOLDER_KEY` in `.env`.
The program sends it as the documented `X-UIPATH-FolderKey` header.

If `UIPATH_FOLDER_KEY` is not set, the report first calls `odata/Folders` to
discover every accessible folder. That requires tenant-level **Folders: View**
permission (or the corresponding explicit Folders application scope). If the
app should access only one folder, set its GUID as `UIPATH_FOLDER_KEY` and an
optional `UIPATH_FOLDER_NAME`; the discovery call is then skipped.

Some tenants require folder routing for every Jobs request. If folder discovery
is forbidden, configure either `UIPATH_FOLDER_KEY` (preferred) or the exact
fully qualified `UIPATH_FOLDER_PATH` in `.env`. The application must also be
assigned to that folder with Jobs View and the other reporting permissions.

### Authentication request

The program sends a form-encoded POST to:

```text
https://cloud.uipath.com/{organization}/identity_/connect/token
```

with `grant_type=client_credentials`, the App ID, App Secret, and requested
scope. It then calls:

```text
https://cloud.uipath.com/{organization}/{tenant}/orchestrator_/...
```

using `Authorization: Bearer {access_token}`. Client-credentials tokens last
about one hour and do not use refresh tokens; the program requests a new token
each time it starts.

The real `.env` is excluded from Git. Rotate any secret that has been pasted
into chat, and update `UIPATH_APP_SECRET` with the replacement.

## Run

Install the CA certificate bundle used for HTTPS verification:

```powershell
python -m pip install --upgrade certifi
```

```powershell
python main.py --auth-only
python main.py
python main.py "/odata/Jobs?$top=5"
```

The default API check requests one machine. A `401` usually means the App ID,
secret, grant type, or scope is wrong. A `403` usually means the app lacks the
needed UiPath scope or tenant/folder role. The country-restriction `403` seen on
this machine happens before UiPath evaluates the application credentials, so it
does not prove or disprove that the App ID and secret are valid.

An OAuth `unauthorized_client` response means the App ID exists but UiPath has
not enabled the `client_credentials` grant for it. Edit the external application
and ensure at least one Orchestrator permission is selected and saved under
**Application Scope(s)**, not merely **User Scope(s)**. If the application was
configured incorrectly, creating a new confidential application with only
Application Scope(s) is often the clearest fix. A placeholder redirect URL does
not change which OAuth grants are enabled.
