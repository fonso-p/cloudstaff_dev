"""Run the full ICP (Ideal Customer Profile) Analytics pipeline end to end.

Usage (from repo root):
    .venv/Scripts/python.exe ICP/run_pipeline.py
"""
from __future__ import annotations

import sys
from pathlib import Path

# Ensure ICP/ is on sys.path whether invoked from repo root or ICP/
ICP_DIR = Path(__file__).resolve().parent
if str(ICP_DIR) not in sys.path:
    sys.path.insert(0, str(ICP_DIR))

from icp_pipeline import (  # noqa: E402
    step1_load,
    step2_enrich,
    step3_cohorts,
    step4_profiles,
    step5_models_lookalikes,
    step6_outputs,
)


def run_all(
    write_excel: bool = True,
    write_json: bool = True,
    as_of=None,
    log=print,
) -> dict:
    loaded = step1_load.run(as_of=as_of, log=log)
    enriched = step2_enrich.run(loaded, log=log)
    cohorts = step3_cohorts.run(enriched, log=log)
    profiles = step4_profiles.run(cohorts, log=log)
    models = step5_models_lookalikes.run(cohorts, profiles, log=log)

    res = {
        "meta": cohorts["meta"],
        "loaded": loaded,
        "enriched": enriched,
        "cohorts": cohorts,
        "profiles": profiles,
        "models": models,
    }
    if write_excel:
        res["workbook_path"] = step6_outputs.write_workbook(res, log=log)
    if write_json:
        res["dashboard_json_path"] = step6_outputs.write_dashboard_json(res, log=log)
    return res


if __name__ == "__main__":
    run_all(write_excel=True, write_json=True)
