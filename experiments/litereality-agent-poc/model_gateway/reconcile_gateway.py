"""Reconcile request records with the gateway's own spend log (issue #29). Standard library only.

    python reconcile_gateway.py RECORDS.jsonl [--run RUN_ID] [--out report.json]

For every gateway record (endpoint `gateway:...`) the matching spend-log row is looked up by the
provider generation id (`provider_request_id` = OpenRouter `gen-...` = spend log `request_id`).
The report lists, per record: found or not, the concrete model the alias resolved to, and whether
status, tokens and cost agree. Spend-log rows of the same key and time window that no record
claims are listed too (e.g. requests made outside the client).

Known limit (README finding 6): the spend log keeps one row per request; inner gateway retries or
fallback attempts that failed are not separate rows, so they cannot be reconciled here. The
client records them via the gateway's attempted_retries/attempted_fallbacks headers.
Needs LITELLM_MASTER_KEY (from .env) to read the spend log; it is never printed.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
import urllib.parse
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
BASE = "http://127.0.0.1:4000"


def read_env(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    if path.is_file():
        for line in path.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                out[k.strip()] = v.strip()
    return out


def spend_logs(master: str, start: str, end: str, base: str = BASE) -> list[dict]:
    q = urllib.parse.urlencode({"start_date": start, "end_date": end, "summarize": "false"})
    req = urllib.request.Request(f"{base}/spend/logs?{q}", headers={"Authorization": f"Bearer {master}"})
    with urllib.request.urlopen(req, timeout=60) as r:
        data = json.loads(r.read())
    return data if isinstance(data, list) else data.get("data", [])


def reconcile(records: list[dict], rows: list[dict], tol_usd: float = 1e-9) -> dict:
    by_id = {r.get("request_id"): r for r in rows}
    items, claimed = [], set()
    for rec in records:
        if not str(rec.get("endpoint", "")).startswith("gateway:"):
            continue
        cid = rec.get("provider_request_id")
        row = by_id.get(cid) if cid else None
        item = {"request_id": rec["request_id"], "role": rec.get("role"), "call_id": cid, "found": row is not None}
        if row is not None:
            claimed.add(cid)
            rec_cost = rec.get("cost_usd")
            row_cost = row.get("spend")
            checks = {
                "status": (rec.get("status") == "ok") == (row.get("status") in (None, "success")),
                "input_tokens": rec.get("input_tokens") in (None, row.get("prompt_tokens")),
                "output_tokens": rec.get("output_tokens") in (None, row.get("completion_tokens")),
                # unknown record cost is not compared as 0; it stays a gap in the report
                "cost": None if rec_cost is None else abs(float(rec_cost) - float(row_cost or 0.0)) <= tol_usd,
            }
            item.update(resolved_model=row.get("model"), model_group=row.get("model_group"),
                        record_cost_usd=rec_cost, gateway_spend_usd=row_cost, checks=checks,
                        agree=all(v is not False for v in checks.values()))
        items.append(item)
    unclaimed = [{"request_id": r.get("request_id"), "model_group": r.get("model_group"), "model": r.get("model"),
                  "status": r.get("status"), "spend": r.get("spend"), "startTime": r.get("startTime")}
                 for r in rows if r.get("request_id") not in claimed]
    found = [i for i in items if i["found"]]
    return {
        "records": len(items), "matched": len(found), "unmatched_records": len(items) - len(found),
        "all_matched_agree": all(i.get("agree") for i in found) if found else None,
        "record_cost_known_usd": round(sum(float(i["record_cost_usd"]) for i in found if i.get("record_cost_usd") is not None), 6),
        "gateway_spend_usd": round(sum(float(i.get("gateway_spend_usd") or 0.0) for i in found), 6),
        "items": items, "gateway_rows_not_in_records": unclaimed,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("records", type=Path)
    ap.add_argument("--run", default=None, help="only records of this run_id")
    ap.add_argument("--out", type=Path, default=None)
    ap.add_argument("--apply", action="store_true",
                    help="write resolved_model back into the records file; a record with unknown cost also gets "
                         "the gateway spend as an estimate (providers like TUDaGPT send no cost)")
    args = ap.parse_args()

    records = [json.loads(x) for x in args.records.read_text(encoding="utf-8").splitlines() if x.strip()]
    if args.run:
        records = [r for r in records if r.get("run_id") == args.run]
    gw = [r for r in records if str(r.get("endpoint", "")).startswith("gateway:")]
    if not gw:
        print("no gateway records"); return 2
    master = read_env(HERE / ".env").get("LITELLM_MASTER_KEY", "")
    if not master:
        print("LITELLM_MASTER_KEY missing in .env"); return 2
    t0 = min(dt.datetime.fromisoformat(r["started_utc"]) for r in gw) - dt.timedelta(days=1)
    t1 = max(dt.datetime.fromisoformat(r["finished_utc"]) for r in gw) + dt.timedelta(days=1)
    rows = spend_logs(master, t0.date().isoformat(), t1.date().isoformat())
    lo = min(dt.datetime.fromisoformat(r["started_utc"]) for r in gw) - dt.timedelta(minutes=2)
    hi = max(dt.datetime.fromisoformat(r["finished_utc"]) for r in gw) + dt.timedelta(minutes=2)

    def in_window(row):
        try:
            ts = dt.datetime.fromisoformat(str(row.get("startTime")).replace("Z", "+00:00"))
            return lo <= ts <= hi
        except ValueError:
            return False

    report = reconcile(records, [r for r in rows if in_window(r)])
    report["generated_utc"] = dt.datetime.now(dt.timezone.utc).isoformat()
    report["run_id"] = args.run
    text = json.dumps(report, indent=2)
    if args.out:
        args.out.write_text(text, encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items() if k not in ("items", "gateway_rows_not_in_records")}, indent=1))
    for i in report["items"]:
        print(f"  {i['role']:12s} found={i['found']} model={i.get('resolved_model')} agree={i.get('agree')} "
              f"cost rec={i.get('record_cost_usd')} gw={i.get('gateway_spend_usd')}")
    if args.apply:
        by_req = {i["request_id"]: i for i in report["items"] if i.get("found")}
        all_lines = [json.loads(x) for x in args.records.read_text(encoding="utf-8").splitlines() if x.strip()]
        for r in all_lines:
            i = by_req.get(r.get("request_id"))
            if not i:
                continue
            r["resolved_model"] = i.get("resolved_model")
            if r.get("cost_status") == "unknown" and i.get("gateway_spend_usd") is not None:
                # The provider sent no cost; the gateway priced the request from its own price table.
                r.update(cost_usd=float(i["gateway_spend_usd"]), cost_status="known", cost_kind="estimated",
                         pricing_source="gateway spend log (litellm_config.yaml price table)",
                         pricing_date=report["generated_utc"][:10])
        args.records.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in all_lines), encoding="utf-8")
    return 0 if report["unmatched_records"] == 0 and report["all_matched_agree"] else 1


if __name__ == "__main__":
    sys.exit(main())
