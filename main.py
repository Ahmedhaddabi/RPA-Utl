import requests
import pandas as pd
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

import certifi


def load_dotenv(path=Path(__file__).with_name(".env")):
    """Load KEY=VALUE settings without replacing existing environment values."""
    if not path.is_file():
        return
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        os.environ.setdefault(key.strip(), value)


load_dotenv()


def required_setting(name):
    value = os.getenv(name)
    if not value:
        raise RuntimeError(f"Missing {name} in .env")
    return value


CLOUD_URL = os.getenv("UIPATH_CLOUD_URL", "https://cloud.uipath.com").rstrip("/")
ORGANIZATION = required_setting("UIPATH_ORGANIZATION")
TENANT = required_setting("UIPATH_TENANT")
APP_ID = required_setting("UIPATH_APP_ID")
APP_SECRET = required_setting("UIPATH_APP_SECRET")
SCOPE = os.getenv("UIPATH_SCOPE", "OR.Default")
FOLDER_KEY = os.getenv("UIPATH_FOLDER_KEY")
FOLDER_PATH = os.getenv("UIPATH_FOLDER_PATH")
FOLDER_NAME = os.getenv("UIPATH_FOLDER_NAME", "Configured folder")

BASE_URL = (
    f"{CLOUD_URL}/{ORGANIZATION}/{TENANT}/orchestrator_"
)

TOKEN_URL = f"{CLOUD_URL}/{ORGANIZATION}/identity_/connect/token"

DATE_FROM = os.getenv("UIPATH_DATE_FROM", "2026-07-01T00:00:00Z")
DATE_TO = os.getenv("UIPATH_DATE_TO", "2026-08-01T00:00:00Z")

session = requests.Session()
session.verify = certifi.where()
session.headers.update({"Accept": "application/json"})


def authenticate():
    """Obtain a one-hour bearer token using OAuth client credentials."""
    response = session.post(
        TOKEN_URL,
        data={
            "grant_type": "client_credentials",
            "client_id": APP_ID,
            "client_secret": APP_SECRET,
            "scope": SCOPE,
        },
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        timeout=60,
    )
    if not response.ok:
        message = response.text
        if "UiPath platform is not available in your country" in message:
            message = "UiPath platform is not available in your country."
        else:
            try:
                payload = response.json()
                oauth_error = payload.get("error")
                if oauth_error == "unauthorized_client":
                    message = (
                        "UiPath has not enabled client_credentials for this App ID. "
                        "Edit the confidential External Application, add and save at "
                        "least one Orchestrator permission under Application Scope(s) "
                        "(not only User Scope(s)), then retry. A redirect URL does not "
                        "enable this grant."
                    )
                elif oauth_error == "invalid_client":
                    message = (
                        "UiPath rejected the App ID or App Secret. Generate a new secret "
                        "and update UIPATH_APP_SECRET in .env."
                    )
                elif oauth_error == "invalid_scope":
                    message = (
                        f"UiPath rejected UIPATH_SCOPE={SCOPE!r}. Ensure the app has "
                        "the corresponding Application Scope(s), or use OR.Default "
                        "with assigned Orchestrator tenant/folder roles."
                    )
                else:
                    message = payload.get("error_description") or payload.get("message") or payload
            except ValueError:
                message = message[:500]
        raise RuntimeError(f"UiPath authentication failed ({response.status_code}): {message}")

    payload = response.json()
    access_token = payload.get("access_token")
    if not access_token:
        raise RuntimeError("UiPath authentication response has no access_token")
    if str(payload.get("token_type", "Bearer")).lower() != "bearer":
        raise RuntimeError("UiPath returned an unsupported token type")
    return access_token


try:
    ACCESS_TOKEN = authenticate()
except RuntimeError as error:
    print(f"Error: {error}", file=sys.stderr)
    raise SystemExit(1) from None

headers = {
    "Authorization": f"Bearer {ACCESS_TOKEN}",
    "Accept": "application/json"
}


def get_all_pages(url, request_headers):
    records = []

    while url:
        response = session.get(
            url,
            headers=request_headers,
            timeout=60
        )
        if not response.ok:
            try:
                error_payload = response.json()
                details = (
                    error_payload.get("message")
                    or error_payload.get("error", {}).get("message")
                    or error_payload
                )
            except (ValueError, AttributeError):
                details = response.text[:500]
            raise RuntimeError(
                f"UiPath API request failed ({response.status_code}) for "
                f"{response.url}: {details}"
            )

        payload = response.json()
        records.extend(payload.get("value", []))

        # UiPath/OData pagination
        url = payload.get("@odata.nextLink")

    return records


# A configured folder key/path avoids requiring tenant-wide Folders.View permission.
if FOLDER_KEY or FOLDER_PATH:
    folders = [
        {
            "Key": FOLDER_KEY,
            "Path": FOLDER_PATH,
            "DisplayName": FOLDER_NAME,
            "FullyQualifiedName": FOLDER_NAME,
        }
    ]
else:
    folders_url = (
        f"{BASE_URL}/odata/Folders"
        "?$select=Id,Key,DisplayName,FullyQualifiedName"
    )
    try:
        folders = get_all_pages(folders_url, headers)
    except RuntimeError as error:
        print(f"Error: {error}", file=sys.stderr)
        print(
            "This tenant requires folder routing. Set UIPATH_FOLDER_KEY (preferred) "
            "or UIPATH_FOLDER_PATH in .env, or grant the app tenant-level Folders "
            "View permission.",
            file=sys.stderr,
        )
        raise SystemExit(1) from None

all_jobs = []
had_api_errors = False

for folder in folders:
    folder_headers = headers.copy()
    if folder.get("Key"):
        folder_headers["X-UiPath-FolderKey"] = folder["Key"]
    elif folder.get("Path"):
        folder_headers["X-UiPath-FolderPath"] = folder["Path"]

    jobs_url = (
        f"{BASE_URL}/odata/Jobs"
        f"?$filter=StartTime ge {DATE_FROM} "
        f"and StartTime lt {DATE_TO}"
        f"&$expand=Release,Robot,Machine"
        f"&$orderby=StartTime asc"
    )

    try:
        jobs = get_all_pages(jobs_url, folder_headers)

        for job in jobs:
            release = job.get("Release") or {}
            robot = job.get("Robot") or {}
            machine = job.get("Machine") or {}

            all_jobs.append({
                "JobId": job.get("Id"),
                "Folder": (
                    folder.get("FullyQualifiedName")
                    or folder.get("DisplayName")
                    or job.get("OrganizationUnitId")
                    or job.get("FolderId")
                    or "Accessible folder"
                ),
                "Process": (
                    release.get("Name")
                    or release.get("ProcessKey")
                    or job.get("ReleaseName")
                    or "Unknown"
                ),
                "State": job.get("State"),
                "StartTime": job.get("StartTime"),
                "EndTime": job.get("EndTime"),
                "CreationTime": job.get("CreationTime"),
                "Robot": robot.get("Name"),
                "Machine": machine.get("Name"),
                "Source": job.get("Source")
            })

        print(
            f"Pulled {len(jobs)} jobs from "
            f"{folder.get('DisplayName') or 'accessible folders'}"
        )

    except (requests.HTTPError, RuntimeError) as error:
        had_api_errors = True
        print(
            f"Could not retrieve folder "
            f"{folder.get('DisplayName') or 'accessible folders'}: {error}"
        )


jobs_df = pd.DataFrame(all_jobs)

if had_api_errors and jobs_df.empty:
    print("The report stopped because no folder API request succeeded.", file=sys.stderr)
    raise SystemExit(1)

# A linked process can sometimes appear through multiple folders
if not jobs_df.empty:
    jobs_df = jobs_df.drop_duplicates(
        subset=["JobId", "Folder"]
    )

    jobs_df["StartTime"] = pd.to_datetime(
        jobs_df["StartTime"],
        utc=True,
        errors="coerce"
    )

    jobs_df["EndTime"] = pd.to_datetime(
        jobs_df["EndTime"],
        utc=True,
        errors="coerce"
    )

    # Include elapsed time for jobs that are currently running
    current_time = pd.Timestamp(datetime.now(timezone.utc))

    jobs_df["EffectiveEndTime"] = jobs_df["EndTime"].fillna(
        current_time
    )

    jobs_df["DurationHours"] = (
        jobs_df["EffectiveEndTime"] - jobs_df["StartTime"]
    ).dt.total_seconds() / 3600

    jobs_df.loc[
        jobs_df["DurationHours"] < 0,
        "DurationHours"
    ] = 0

    process_summary = (
        jobs_df.groupby("Process", dropna=False)
        .agg(
            Executions=("JobId", "nunique"),
            ExecutionHours=("DurationHours", "sum"),
            AverageDurationMinutes=(
                "DurationHours",
                lambda values: values.mean() * 60
            ),
            MaximumDurationMinutes=(
                "DurationHours",
                lambda values: values.max() * 60
            ),
            Successful=(
                "State",
                lambda values: (values == "Successful").sum()
            ),
            Faulted=(
                "State",
                lambda values: (values == "Faulted").sum()
            ),
            Failed=(
                "State",
                lambda values: (values == "Failed").sum()
            ),
            Stopped=(
                "State",
                lambda values: (values == "Stopped").sum()
            ),
            Running=(
                "State",
                lambda values: (values == "Running").sum()
            ),
            Pending=(
                "State",
                lambda values: (values == "Pending").sum()
            ),
            Stopping=(
                "State",
                lambda values: (values == "Stopping").sum()
            ),
            Terminating=(
                "State",
                lambda values: (values == "Terminating").sum()
            ),
            Suspended=(
                "State",
                lambda values: (values == "Suspended").sum()
            ),
            Resumed=(
                "State",
                lambda values: (values == "Resumed").sum()
            )
        )
        .reset_index()
    )

    process_summary["SuccessRatePercent"] = (
        process_summary["Successful"]
        / process_summary["Executions"]
        * 100
    )

    total_execution_hours = process_summary[
        "ExecutionHours"
    ].sum()

    process_summary["WorkloadSharePercent"] = (
        process_summary["ExecutionHours"]
        / total_execution_hours
        * 100
        if total_execution_hours > 0
        else 0
    )

    process_summary = process_summary.sort_values(
        "ExecutionHours",
        ascending=False
    )

    total_executions = int(process_summary["Executions"].sum())
    total_successful = int(process_summary["Successful"].sum())
    total_faulted = int(process_summary["Faulted"].sum())
    total_failed = int(process_summary["Failed"].sum())
    total_stopped = int(process_summary["Stopped"].sum())
    total_running = int(process_summary["Running"].sum())
    total_pending = int(process_summary["Pending"].sum())
    total_stopping = int(process_summary["Stopping"].sum())
    total_terminating = int(process_summary["Terminating"].sum())
    total_suspended = int(process_summary["Suspended"].sum())
    total_resumed = int(process_summary["Resumed"].sum())
    total_row = pd.DataFrame([{
        "Process": "TOTAL",
        "Executions": total_executions,
        "ExecutionHours": total_execution_hours,
        "AverageDurationMinutes": (
            jobs_df["DurationHours"].mean() * 60
            if total_executions else 0
        ),
        "MaximumDurationMinutes": (
            jobs_df["DurationHours"].max() * 60
            if total_executions else 0
        ),
        "Successful": total_successful,
        "Faulted": total_faulted,
        "Failed": total_failed,
        "Stopped": total_stopped,
        "Running": total_running,
        "Pending": total_pending,
        "Stopping": total_stopping,
        "Terminating": total_terminating,
        "Suspended": total_suspended,
        "Resumed": total_resumed,
        "SuccessRatePercent": (
            total_successful / total_executions * 100
            if total_executions else 0
        ),
        "WorkloadSharePercent": (
            100.0 if total_execution_hours > 0 else 0.0
        ),
    }])
    process_summary = pd.concat(
        [process_summary, total_row], ignore_index=True
    )

    jobs_df.to_excel(
        "uipath_job_details.xlsx",
        index=False
    )

    process_summary.to_excel(
        "uipath_process_utilization.xlsx",
        index=False
    )

    print(process_summary.to_string(index=False))

else:
    detail_columns = [
        "JobId", "Folder", "Process", "State", "StartTime", "EndTime",
        "CreationTime", "Robot", "Machine", "Source", "EffectiveEndTime",
        "DurationHours"
    ]
    jobs_df = pd.DataFrame(columns=detail_columns)
    process_summary = pd.DataFrame([{
        "Process": "TOTAL",
        "Executions": 0,
        "ExecutionHours": 0.0,
        "AverageDurationMinutes": 0.0,
        "MaximumDurationMinutes": 0.0,
        "Successful": 0,
        "Faulted": 0,
        "Failed": 0,
        "Stopped": 0,
        "Running": 0,
        "Pending": 0,
        "Stopping": 0,
        "Terminating": 0,
        "Suspended": 0,
        "Resumed": 0,
        "SuccessRatePercent": 0.0,
        "WorkloadSharePercent": 0.0,
    }])

    jobs_df.to_excel("uipath_job_details.xlsx", index=False)
    process_summary.to_excel(
        "uipath_process_utilization.xlsx", index=False
    )

    print("No jobs were returned; a zero-value report was created.")
    print(process_summary.to_string(index=False))
