"""Deterministic identity, research, and publication batch commands."""

import argparse
import asyncio
import os
import sys
import uuid
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from pydantic import TypeAdapter

from company_bi.agent import research_company
from company_bi.batch import run_batch
from company_bi.ingest import InputFileError, read_input, resolve_file
from company_bi.models import BatchResult
from company_bi.nip import InvalidNIP, validate_nip
from company_bi.registry import RegistryLookupError, lookup_company


def _research(nip_value: str, output: Path | None, model: str) -> int:
    try:
        nip = validate_nip(nip_value)
    except InvalidNIP as error:
        print(f"INVALID_NIP: {error}", file=sys.stderr)
        return 2
    if not os.environ.get("TAVILY_API_KEY"):
        print("CONFIG_ERROR: TAVILY_API_KEY is required", file=sys.stderr)
        return 2
    if model.startswith("openai:") and not os.environ.get("OPENAI_API_KEY"):
        print("CONFIG_ERROR: OPENAI_API_KEY is required for the selected model", file=sys.stderr)
        return 2
    if model.startswith("pirouter:") and not os.environ.get("PIROUTER_API_KEY"):
        print("CONFIG_ERROR: PIROUTER_API_KEY is required for the selected model", file=sys.stderr)
        return 2
    try:
        identity, source = lookup_company(nip, datetime.now(ZoneInfo("Europe/Warsaw")).date())
    except RegistryLookupError as error:
        print(f"{error.code}: {error}", file=sys.stderr)
        return 2
    if identity is None:
        print("COMPANY_NOT_FOUND: no identity resolved in the MF register", file=sys.stderr)
        return 2
    run = asyncio.run(research_company(identity, [source], model=model))
    path = output or (
        Path("runs") / nip / datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ") / "research.json"
    )
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(run.model_dump_json(indent=2) + "\n", encoding="utf-8")
    except OSError as error:
        print(f"FILE_ERROR: {error}", file=sys.stderr)
        return 2
    print(f"Wrote one research draft and retained sources to {path}")
    print(run.diagnostics.model_dump_json())
    return 1 if run.diagnostics.status == "failed" else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="company-bi")
    commands = parser.add_subparsers(dest="command", required=True)
    resolve = commands.add_parser("resolve", help="Resolve CSV/XLSX NIPs into identity records")
    resolve.add_argument("input", type=Path)
    resolve.add_argument("--output", type=Path, default=Path("outputs/identities.json"))
    research = commands.add_parser("research", help="Research one deterministically resolved NIP")
    research.add_argument("nip")
    research.add_argument("--output", type=Path)
    research.add_argument(
        "--model", default=os.environ.get("COMPANY_BI_MODEL", "openai-codex:gpt-6-luna")
    )
    batch = commands.add_parser("batch", help="Research and publish a CSV/XLSX NIP batch")
    batch.add_argument("input", type=Path)
    batch.add_argument("--output-dir", type=Path, default=Path("outputs"))
    batch.add_argument("--runs-dir", type=Path, default=Path("runs"))
    batch.add_argument(
        "--model", default=os.environ.get("COMPANY_BI_MODEL", "openai-codex:gpt-6-luna")
    )
    batch.add_argument("--retry-partial", action="store_true")
    batch.add_argument("--retry-failed", action="store_true")
    batch.add_argument("--force", action="store_true")
    evaluate = commands.add_parser("eval", help="Run offline deterministic evaluation")
    evaluate.add_argument("--dataset", type=Path, default=Path("examples/evals/dataset.json"))
    evaluate.add_argument("--output-dir", type=Path, default=Path("outputs/evals"))
    verify = commands.add_parser("verify", help="Verify a retained research run offline")
    verify.add_argument("research_run", type=Path)
    verify.add_argument("--output-dir", type=Path, required=True)
    dossier = commands.add_parser("dossier", help="Render an offline verified Polish PDF dossier")
    dossier.add_argument("research_run", type=Path)
    dossier.add_argument("--output-dir", type=Path, required=True)
    dossier.add_argument("--synthetic", action="store_true")
    report_command = commands.add_parser(
        "report", help="Generate a deterministic MF + KRS company report for one Polish NIP"
    )
    report_command.add_argument("nip")
    report_command.add_argument("--output-dir", type=Path, default=Path("outputs"))
    bi_command = commands.add_parser(
        "bi",
        help="Generate an AI-powered 10-section Company Intelligence report for one Polish NIP",
    )
    bi_command.add_argument("nip")
    bi_command.add_argument("--output-dir", type=Path, default=Path("outputs"))
    bi_command.add_argument(
        "--model", default=os.environ.get("COMPANY_BI_MODEL", "openai-codex:gpt-6-luna")
    )
    bi_command.add_argument("--no-ai", action="store_true")
    bi_batch_cmd = commands.add_parser(
        "bi-batch",
        help="Process a CSV/XLSX list of NIPs through Snapshot (default) or explicit BI modes",
    )
    bi_batch_cmd.add_argument("input", type=Path)
    bi_batch_cmd.add_argument("--output-dir", type=Path, default=Path("outputs"))
    bi_batch_cmd.add_argument(
        "--model", default=os.environ.get("COMPANY_BI_MODEL", "openai-codex:gpt-6-luna")
    )
    bi_batch_cmd.add_argument(
        "--ai", action="store_true", help="Explicitly consent to LLM Deep Intelligence per row"
    )
    bi_batch_cmd.add_argument(
        "--no-ai", action="store_true", help="Run web acquisition without LLM calls"
    )
    bi_batch_cmd.add_argument(
        "--snapshot-only",
        action="store_true",
        help="Run deterministic MF+KRS snapshots only (default)",
    )
    serve_command = commands.add_parser("serve", help="Run the local browser UI on 127.0.0.1")
    serve_command.add_argument("--port", type=int, default=8000)
    serve_command.add_argument("--output-dir", type=Path, default=Path("outputs"))
    args = parser.parse_args(argv)
    if args.command == "bi":
        from company_bi.bi_pipeline import generate_bi_report

        if not args.no_ai:
            if args.model.startswith("openai:") and not os.environ.get("OPENAI_API_KEY"):
                print(
                    "CONFIG_ERROR: OPENAI_API_KEY is required for the selected model",
                    file=sys.stderr,
                )
                return 2
            if args.model.startswith("pirouter:") and not os.environ.get("PIROUTER_API_KEY"):
                print(
                    "CONFIG_ERROR: PIROUTER_API_KEY is required for the selected model",
                    file=sys.stderr,
                )
                return 2
        try:
            bi_outcome = generate_bi_report(
                args.nip,
                output_dir=args.output_dir,
                trigger="cli",
                model=args.model,
                use_ai=not args.no_ai,
            )
        except OSError as error:
            print(f"FILE_ERROR: {error}", file=sys.stderr)
            return 2
        if not bi_outcome.ok:
            print(f"{bi_outcome.error_code}: {bi_outcome.error_message}", file=sys.stderr)
            return 2
        assert bi_outcome.report is not None and bi_outcome.report_dir is not None
        exec_info = bi_outcome.report.execution
        print(
            f"Wrote BI report for {bi_outcome.report.company_name} (NIP {bi_outcome.report.nip}, "
            f"{bi_outcome.report.completeness.status}: "
            f"{bi_outcome.report.completeness.supported_fields}/"
            f"{bi_outcome.report.completeness.total_fields} tracked areas, "
            f"{len(bi_outcome.report.sources)} sources, AI={exec_info.ai_status}, "
            f"{exec_info.duration_ms} ms) to {bi_outcome.report_dir}"
        )
        print(f"Run ID: {bi_outcome.report.run_id}")
        return 0
    if args.command == "bi-batch":
        import csv as _csv

        from company_bi.bi_pipeline import generate_bi_report
        from company_bi.report import csv_safe_cell, generate_report

        if args.ai and (args.no_ai or args.snapshot_only):
            print(
                "BATCH_ERROR: --ai cannot be combined with --no-ai or --snapshot-only",
                file=sys.stderr,
            )
            return 2
        if args.no_ai and args.snapshot_only:
            print(
                "BATCH_ERROR: --no-ai cannot be combined with --snapshot-only",
                file=sys.stderr,
            )
            return 2
        if args.ai:
            if args.model.startswith("openai:") and not os.environ.get("OPENAI_API_KEY"):
                print(
                    "CONFIG_ERROR: OPENAI_API_KEY is required for the selected model",
                    file=sys.stderr,
                )
                return 2
            if args.model.startswith("pirouter:") and not os.environ.get("PIROUTER_API_KEY"):
                print(
                    "CONFIG_ERROR: PIROUTER_API_KEY is required for the selected model",
                    file=sys.stderr,
                )
                return 2

        try:
            entries = read_input(args.input)
        except InputFileError as error:
            print(f"BATCH_ERROR: {error}", file=sys.stderr)
            return 2
        if not entries:
            print("BATCH_ERROR: Input file contains no NIP rows", file=sys.stderr)
            return 2
        max_cli_batch_rows = 25
        if len(entries) > max_cli_batch_rows:
            print(
                f"BATCH_ERROR: Input exceeds max {max_cli_batch_rows} rows per CLI batch "
                f"(got {len(entries)})",
                file=sys.stderr,
            )
            return 2

        batch_id = f"{datetime.now(UTC).strftime('%Y%m%dT%H%M%S%fZ')}-{uuid.uuid4().hex[:6]}"
        batches_root = args.output_dir / "batches"
        batch_dir = batches_root / batch_id
        summary_path = batch_dir / "batch_summary.csv"
        if args.input.resolve() == summary_path.resolve():
            print("BATCH_ERROR: Output summary path cannot overwrite input file", file=sys.stderr)
            return 2
        batch_dir.mkdir(parents=True, exist_ok=True)
        for dpath in (args.output_dir, batches_root, batch_dir):
            try:
                os.chmod(dpath, 0o700)
            except OSError:
                pass

        header = [
            "row_number",
            "input_nip",
            "nip",
            "status",
            "company_name",
            "run_id",
            "error_code",
            "error_message",
        ]

        def write_batch_summary(rows_to_write: list[list[object]]) -> None:
            tmp_path = summary_path.with_name(f"{summary_path.name}.tmp")
            try:
                with tmp_path.open("w", encoding="utf-8", newline="") as handle:
                    writer = _csv.writer(handle)
                    writer.writerow(header)
                    for row in rows_to_write:
                        writer.writerow([csv_safe_cell(c) for c in row])
                os.replace(tmp_path, summary_path)
                try:
                    os.chmod(summary_path, 0o600)
                except OSError:
                    pass
            finally:
                tmp_path.unlink(missing_ok=True)

        # Default to deterministic Snapshot (MF+KRS only) unless --ai or --no-ai is explicitly given
        run_snapshot_mode = not (args.ai or args.no_ai)
        summary_rows: list[list[object]] = []
        statuses: list[str] = []
        for row_num, raw_val in entries:
            raw_nip = "" if raw_val is None else str(raw_val).strip()
            if run_snapshot_mode:
                snap = generate_report(raw_nip, output_dir=args.output_dir, trigger="cli")
                st: str = "success" if snap.ok else snap.record.status
                statuses.append(st)
                summary_rows.append(
                    [
                        row_num,
                        raw_nip,
                        snap.report.nip if snap.report else (snap.record.nip or ""),
                        st,
                        snap.report.company_name if snap.report else "",
                        snap.report.run_id if snap.report else "",
                        snap.error_code or "",
                        snap.error_message or "",
                    ]
                )
            else:
                bi = generate_bi_report(
                    raw_nip,
                    output_dir=args.output_dir,
                    trigger="cli",
                    model=args.model,
                    use_ai=bool(args.ai),
                )
                st = bi.record.status
                statuses.append(st)
                summary_rows.append(
                    [
                        row_num,
                        raw_nip,
                        bi.report.nip if bi.report else (bi.record.nip or ""),
                        st,
                        bi.report.company_name if bi.report else "",
                        bi.report.run_id if bi.report else "",
                        bi.error_code or "",
                        bi.error_message or "",
                    ]
                )
            write_batch_summary(summary_rows)
        counts = dict(Counter(statuses))
        print(f"Processed {len(summary_rows)} rows -> {summary_path}: {counts}")
        return 0
    if args.command == "report":
        from company_bi.report import generate_report

        try:
            outcome = generate_report(args.nip, output_dir=args.output_dir, trigger="cli")
        except OSError as error:
            print(f"FILE_ERROR: {error}", file=sys.stderr)
            return 2
        if not outcome.ok:
            print(f"{outcome.error_code}: {outcome.error_message}", file=sys.stderr)
            return 2
        assert outcome.report is not None and outcome.report_dir is not None
        print(
            f"Wrote report for {outcome.report.company_name} (NIP {outcome.report.nip}, "
            f"{outcome.report.completeness.status}: "
            f"{outcome.report.completeness.supported_fields}/"
            f"{outcome.report.completeness.total_fields} fields supported) to {outcome.report_dir}"
        )
        print(f"Run ID: {outcome.report.run_id}")
        return 0
    if args.command == "serve":
        from company_bi.web import serve

        try:
            serve(port=args.port, output_dir=args.output_dir)
        except OSError as error:
            print(f"SERVER_ERROR: {error}", file=sys.stderr)
            return 2
        return 0
    if args.command == "dossier":
        from company_bi.dossier import DossierError, write_dossier

        try:
            result = write_dossier(args.research_run, args.output_dir, synthetic=args.synthetic)
        except (OSError, ValueError) as error:
            message = (
                str(error) if isinstance(error, DossierError) else "Input/output operation failed"
            )
            print(f"DOSSIER_ERROR: {message[:500]}", file=sys.stderr)
            return 2
        print(
            f"Wrote {'dossier' if result.exit_code == 0 else 'diagnostics only'} "
            f"to {result.manifest_path.parent}"
        )
        return result.exit_code
    if args.command == "verify":
        from company_bi.verification import write_verification

        try:
            report = write_verification(args.research_run, args.output_dir)
        except (OSError, ValueError) as error:
            print(f"VERIFY_ERROR: {error}", file=sys.stderr)
            return 2
        print(f"Wrote offline verification report to {args.output_dir}")
        return 1 if report.status == "not_published" else 0
    if args.command == "eval":
        from company_bi.evaluation import write_reports

        try:
            failed = write_reports(args.dataset, args.output_dir)
        except (OSError, ValueError) as error:
            print(f"EVAL_ERROR: {error}", file=sys.stderr)
            return 2
        print(f"Wrote evaluation results to {args.output_dir}")
        return 1 if failed else 0
    if args.command == "research":
        return _research(args.nip, args.output, args.model)
    if args.command == "batch":
        if not os.environ.get("TAVILY_API_KEY"):
            print("CONFIG_ERROR: TAVILY_API_KEY is required", file=sys.stderr)
            return 2
        if args.model.startswith("openai:") and not os.environ.get("OPENAI_API_KEY"):
            print(
                "CONFIG_ERROR: OPENAI_API_KEY is required for the selected model", file=sys.stderr
            )
            return 2
        if args.model.startswith("pirouter:") and not os.environ.get("PIROUTER_API_KEY"):
            print(
                "CONFIG_ERROR: PIROUTER_API_KEY is required for the selected model",
                file=sys.stderr,
            )
            return 2
        try:
            results = asyncio.run(
                run_batch(
                    args.input,
                    output_dir=args.output_dir,
                    runs_dir=args.runs_dir,
                    model=args.model,
                    retry_partial=args.retry_partial,
                    retry_failed=args.retry_failed,
                    force=args.force,
                )
            )
        except (InputFileError, OSError, ValueError) as error:
            print(f"BATCH_ERROR: {error}", file=sys.stderr)
            return 2
        counts = dict(Counter(result.status for result in results))
        print(f"Processed {len(results)} input rows: {counts}")
        return 1 if any(result.status == "failed" for result in results) else 0
    input_path = Path(args.input)
    output_path = Path(args.output)
    try:
        if input_path.resolve() == output_path.resolve():
            raise InputFileError("Identity output must not overwrite the input file")
        results = resolve_file(input_path)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_bytes(TypeAdapter(list[BatchResult]).dump_json(results, indent=2) + b"\n")
    except (InputFileError, OSError) as error:
        print(f"FILE_ERROR: {error}", file=sys.stderr)
        return 2
    counts = dict(Counter(result.status for result in results))
    print(f"Wrote {len(results)} identity records to {output_path}: {counts}")
    return 0
