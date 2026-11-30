"""Python analytics sandbox: run pandas code against a query result in a child process."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path
from typing import Any

MAX_OUTPUT_CHARS = 20_000

TEMPLATE = """\
import json
import pandas as pd

with open({data_path!r}, encoding="utf-8") as fh:
    rows = json.load(fh)
df = pd.DataFrame(rows)

# ---- user code ----
{user_code}

# ---- output ----
_value = globals().get("result")
if _value is not None:
    if isinstance(_value, str):
        print(_value)
    elif hasattr(_value, "to_string"):
        print(_value.to_string())
    else:
        print(json.dumps(_value, ensure_ascii=False, default=str))
"""


class AnalyticsError(RuntimeError):
    pass


def run_analysis(code: str, rows: list[dict[str, Any]], timeout_seconds: int = 30) -> dict[str, Any]:
    if not code.strip():
        raise AnalyticsError("代码不能为空")
    with tempfile.TemporaryDirectory(prefix="df-analytics-") as tmp:
        tmp_path = Path(tmp)
        data_path = tmp_path / "rows.json"
        script_path = tmp_path / "analysis.py"
        data_path.write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
        script_path.write_text(
            TEMPLATE.format(data_path=str(data_path), user_code=textwrap.indent(code, "")),
            encoding="utf-8",
        )
        try:
            completed = subprocess.run(
                [sys.executable, "-I", str(script_path)],
                capture_output=True,
                text=True,
                timeout=timeout_seconds,
                cwd=str(tmp_path),
            )
        except subprocess.TimeoutExpired as exc:
            raise AnalyticsError(f"执行超时（>{timeout_seconds}s）") from exc

    stdout = (completed.stdout or "")[:MAX_OUTPUT_CHARS]
    stderr = (completed.stderr or "")[:MAX_OUTPUT_CHARS]
    if completed.returncode != 0:
        raise AnalyticsError(stderr.strip() or f"进程退出码 {completed.returncode}")
    return {
        "stdout": stdout,
        "stderr": stderr,
        "rowCount": len(rows),
        "python": sys.version.split()[0],
    }
