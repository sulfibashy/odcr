"""Command line interface: `odcr <command>`. Run `odcr --help` or `odcr <command> --help`."""

from __future__ import annotations

import argparse
import json
import re
import sys
from contextlib import ExitStack
from pathlib import Path
from typing import Any

from . import __version__, samples
from .adapters import ADAPTERS, driver_installed, get_adapter, resolve
from .adapters.base import Adapter
from .config import Config, ConfigError, load_config
from .contract import Contract, ContractError, load_contract
from .lint import lint
from .observe import checkpoint, trace
from .reconcile import load_reconciliation, run_reconciliation
from .repository import ContractRepository, is_git_source
from .runner import run_contract

EXIT_OK, EXIT_FAIL, EXIT_USAGE = 0, 1, 2


def _print(obj: Any, as_json: bool = False) -> None:
    print(json.dumps(obj, indent=2, default=str) if as_json else obj)


def _adapters(config: Config, name: str, stack: ExitStack) -> tuple[Adapter, Adapter]:
    """The data adapter and the meta adapter (the same one unless meta.connection is set)."""
    data = stack.enter_context(get_adapter(config.connection(name)))
    if config.meta_connection and config.meta_connection != name:
        return data, stack.enter_context(get_adapter(config.connection(config.meta_connection)))
    return data, data


def _repo(args: argparse.Namespace, config: Config) -> ContractRepository:
    return ContractRepository.from_config(config, getattr(args, "contracts", None),
                                          getattr(args, "contracts_ref", None))


def _contract(args: argparse.Namespace, config: Config) -> Contract:
    if getattr(args, "contract", None):
        return load_contract(args.contract)
    repo = _repo(args, config)
    if getattr(args, "contract_id", None):
        return repo.get(args.contract_id)
    if getattr(args, "for_object", None):
        hits = repo.find_by_object(args.for_object)
        if not hits:
            raise ContractError(f"No contract in {repo.location} describes '{args.for_object}'")
        if len({c.id for c, _ in hits}) > 1:
            raise ContractError(f"Several contracts describe '{args.for_object}': {sorted({c.id for c, _ in hits})}")
        return hits[0][0]
    raise ContractError("Give a contract file, --contract-id or --for-object")


# ---------------------------------------------------------------------------------------- commands
def cmd_init(args: argparse.Namespace) -> int:
    from .scaffold import scaffold

    interactive = not args.no_input and sys.stdin.isatty()
    directory = args.directory or (args.name if args.name else None)
    if directory is None and not interactive:
        directory = "odcr_project"
    files = scaffold(directory, name=args.name, adapter=args.adapter, meta_schema=args.meta_schema,
                     platform_channel=args.alerts, platform_target=args.alerts_email or "",
                     mail_provider=args.mail, mail_from=args.mail_from or "", force=args.force,
                     interactive=interactive)
    target = files[0].parent  # odcr.yaml sits in the project folder
    for f in files:
        print(f"  create {f.relative_to(target.parent)}")
    info = resolve(next(line.split(":", 1)[1].strip() for line in (target / "odcr.yaml").read_text().splitlines()
                        if line.strip().startswith("type:")))
    extra = info.package
    config_text = (target / "odcr.yaml").read_text()
    keychain = "".join(f"  odcr secret set {n}\n" for n in sorted(set(re.findall(r"\$\{keyring:([^}]+)\}",
                                                                                   config_text))))
    print(f"\nCreated an odcr project for {info.title} in {target.resolve()}\n\nNext steps:\n"
          f"  cd {target.name if target.parent.resolve() == Path.cwd().resolve() else target}\n  pip install {extra}\n  cp .env.example .env      # then fill in the connection\n"
          + keychain +
          "  odcr doctor -C main\n  odcr meta-init -C main\n  odcr seed -C main          # optional sample data\n"
          "  odcr run --contract-id orders -C main\n")
    return EXIT_OK


def cmd_destroy(args: argparse.Namespace) -> int:
    from .scaffold import find_project, project_name, remove_project, user_files

    try:
        root = find_project(args.directory)
    except FileNotFoundError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_USAGE
    if Path.cwd().resolve() == root or root in Path.cwd().resolve().parents:
        print(f"error: you are inside {root}; run `cd {root.parent}` first, then `odcr destroy {root.name}`",
              file=sys.stderr)
        return EXIT_USAGE
    name = project_name(root)
    extra = user_files(root)
    total = sum(1 for p in root.rglob("*") if p.is_file())
    print(f"This deletes the odcr project '{name}' and everything in it:\n  {root}  ({total} files)")
    if extra:
        print(f"\n{len(extra)} of them were not created by odcr init (your own work):")
        for p in extra[:15]:
            print(f"  {p.relative_to(root)}")
        if len(extra) > 15:
            print(f"  ... and {len(extra) - 15} more")
    print("\nTables and meta tables in your databases are NOT touched.")
    if not args.yes:
        if not sys.stdin.isatty():
            print("error: confirmation needed; re-run with --yes to delete without asking", file=sys.stderr)
            return EXIT_USAGE
        answer = input(f"\nType the project name ({name}) to delete it: ").strip()
        if answer != name:
            print("Cancelled; nothing was deleted.")
            return EXIT_FAIL
    removed = remove_project(root)
    print(f"Deleted {root} ({removed} files). Start again with: odcr init")
    return EXIT_OK


def cmd_secret(args: argparse.Namespace) -> int:
    """Store secrets in the OS keychain (macOS Keychain, Windows Credential Manager, Linux Secret Service)."""
    try:
        import keyring
    except ImportError:
        print("error: the OS keychain needs: pip install 'odcr[keyring]'", file=sys.stderr)
        return EXIT_USAGE
    from .config import KEYRING_SERVICE

    if args.action == "set":
        import getpass

        value = sys.stdin.readline().rstrip("\n") if args.stdin else getpass.getpass(f"Value for {args.name}: ")
        if not value:
            print("error: empty value; nothing stored", file=sys.stderr)
            return EXIT_USAGE
        keyring.set_password(KEYRING_SERVICE, args.name, value)
        print(f"Stored {args.name} in the OS keychain. Use it in odcr.yaml as ${{keyring:{args.name}}}")
    elif args.action == "delete":
        try:
            keyring.delete_password(KEYRING_SERVICE, args.name)
        except Exception:  # noqa: BLE001
            print(f"{args.name} was not in the keychain")
            return EXIT_FAIL
        print(f"Deleted {args.name} from the OS keychain")
    else:  # check
        found = keyring.get_password(KEYRING_SERVICE, args.name) is not None
        print(f"{args.name}: {'stored' if found else 'not stored'} (backend: {type(keyring.get_keyring()).__name__})")
        return EXIT_OK if found else EXIT_FAIL
    return EXIT_OK


def cmd_adapters(args: argparse.Namespace) -> int:
    rows = []
    for info in ADAPTERS.values():
        rows.append({"adapter": info.name, "platform": info.title, "category": info.category, "where": info.clouds,
                     "install": info.install,
                     "driver_installed": driver_installed(info),
                     "tested": "CI end-to-end" if info.tested == "ci" else "end-to-end with credentials",
                     "aliases": list(info.aliases)})
    if args.json:
        _print(rows, True)
        return EXIT_OK
    print(f"{'adapter':<11} {'installed':<10} {'platform':<30} install")
    for r in rows:
        print(f"{r['adapter']:<11} {'yes' if r['driver_installed'] else 'no':<10} {r['platform']:<30} {r['install']}")
    print("\nCreate a project: odcr init my_project --adapter <adapter>")
    return EXIT_OK


def cmd_doctor(args: argparse.Namespace) -> int:
    config = load_config(args.config)
    opts = config.connection(args.connection)
    info = resolve(opts.get("type", ""))
    print(f"odcr {__version__} on Python {sys.version.split()[0]} ({sys.platform})")
    print(f"connection '{args.connection}': {info.title}")
    adapter = get_adapter(opts)
    print(f"  driver:      {adapter.driver_version()}")
    shown = {k: v for k, v in opts.items() if k in ("host", "port", "database", "user", "username", "account",
                                                     "warehouse", "endpoint", "project", "dataset", "catalog",
                                                     "schema", "path", "storage", "client") and v not in (None, "")}
    print("  settings:    " + ", ".join(f"{k}={v}" for k, v in shown.items())
          + ("  (password set)" if opts.get("password") else ""))
    ok = True
    try:
        adapter.connect()
        adapter.ping()
        print("  connect:     ok")
        print(f"  schema:      {adapter.current_schema()}")
    except Exception as exc:  # noqa: BLE001
        print(f"  connect:     FAILED: {exc}")
        return EXIT_FAIL
    try:
        adapter.meta_ensure(config.meta_schema)
        print(f"  meta tables: ok ({config.meta_schema})")
    except Exception as exc:  # noqa: BLE001
        ok = False
        print(f"  meta tables: FAILED: {exc}\n    (grant create rights, or set meta.connection to another platform)")
    finally:
        adapter.close()
    try:
        repo = _repo(args, config)
        print(f"  contracts:   {len(repo.contracts)} valid, {len(repo.errors)} invalid in {repo.location}")
        ok = ok and not repo.errors
    except (ConfigError, ContractError) as exc:
        print(f"  contracts:   {exc}")
    return EXIT_OK if ok else EXIT_FAIL


def cmd_seed(args: argparse.Namespace) -> int:
    config = load_config(args.config)
    with get_adapter(config.connection(args.connection)) as a:
        target = args.table or ("landing/orders/orders_sample.parquet" if a.dialect == "files" else "orders")
        a.create_sample(target, samples.COLUMNS, samples.ROWS)
    print(f"Loaded {len(samples.ROWS)} sample rows into {target} (batch-001 is clean, batch-002 breaks the contract)")
    return EXIT_OK


def cmd_diff(args: argparse.Namespace) -> int:
    """Breaking changes between two contract versions: two files, or files / folders against a Git ref."""
    from .diff import diff_contracts, doc_at_ref, load_doc

    levels = None
    if args.config or Path("odcr.yaml").is_file():
        try:
            levels = load_config(args.config).classification_levels or None
        except ConfigError:
            levels = None
    pairs: list[tuple[str, dict[str, Any], dict[str, Any]]] = []
    if args.base:
        files: list[Path] = []
        for item in args.paths or ["."]:
            path = Path(item)
            if path.is_dir():
                files += sorted(f for f in path.rglob("*.y*ml") if f.suffix in (".yaml", ".yml"))
            else:
                files.append(path)
        for f in files:
            new = load_doc(f)
            if new.get("kind") != "DataContract":
                continue
            old = doc_at_ref(f, args.base)
            if old is None:
                print(f"{f}: new contract, nothing to compare")
                continue
            pairs.append((str(f), old, new))
    else:
        if len(args.paths) != 2:
            print("error: give OLD and NEW contract files, or files / folders with --base REF", file=sys.stderr)
            return EXIT_USAGE
        pairs.append((args.paths[1], load_doc(args.paths[0]), load_doc(args.paths[1])))
    failed = False
    reports = []
    for name, old, new in pairs:
        result = diff_contracts(old, new, levels)
        failed = failed or not result.ok
        if args.json:
            reports.append({"file": name, "old_version": result.old_version, "new_version": result.new_version,
                            "changes": [c.__dict__ for c in result.changes], "problems": result.problems,
                            "ok": result.ok})
        else:
            print(f"{name}\n{result.summary()}")
    if args.json:
        _print(reports, True)
    return EXIT_FAIL if failed else EXIT_OK


def cmd_lint(args: argparse.Namespace) -> int:
    paths = list(args.paths)
    if paths and len(paths) == 1 and is_git_source(paths[0]):
        args.contracts, paths = paths[0], []
    combined: ContractRepository | None = None
    if not paths:
        config = load_config(args.config)
        combined = _repo(args, config)  # every configured source, so duplicate ids across them are reported
        paths = [combined.location]
    code = EXIT_OK
    for p in paths:
        if combined is not None or Path(p).is_dir():
            repo = combined if combined is not None else ContractRepository.load(p)
            for c in repo.contracts.values():
                code = max(code, _lint_one(c.path or "", args.datacontract_cli))
            for f, problems in repo.errors.items():
                print(f"FAIL {f}")
                for prob in problems:
                    print(f"  error:   {prob}")
                code = EXIT_FAIL
            print(f"\n{len(repo.contracts)} valid contracts, {len(repo.errors)} invalid in {p}")
        else:
            code = max(code, _lint_one(p, args.datacontract_cli))
    return code


def _lint_one(path: str, dc_cli: bool) -> int:
    res = lint(path, use_datacontract_cli=dc_cli)
    print(f"{'OK  ' if res.ok else 'FAIL'} {path}")
    for p in res.problems:
        print(f"  error:   {p}")
    for w in res.warnings:
        print(f"  warning: {w}")
    if res.datacontract_cli:
        print("  datacontract lint:\n    " + res.datacontract_cli.replace("\n", "\n    "))
    return EXIT_OK if res.ok else EXIT_FAIL


def cmd_contracts(args: argparse.Namespace) -> int:
    config = load_config(args.config)
    repo = _repo(args, config)
    rows = [{"id": c.id, "version": c.version, "domain": c.domain, "owner": c.owner,
             "objects": [o.physical_name for o in c.schema], "file": c.path} for c in repo.contracts.values()]
    if args.json:
        _print(rows, True)
    else:
        for r in rows:
            print(f"{r['id']:<24} v{r['version']:<8} {', '.join(r['objects']):<40} {r['file']}")
        print(f"\n{len(rows)} contracts in {repo.location}" + (f", {len(repo.errors)} invalid" if repo.errors else ""))
    return EXIT_OK


def cmd_meta_init(args: argparse.Namespace) -> int:
    config = load_config(args.config)
    with ExitStack() as stack:
        _, meta = _adapters(config, args.connection, stack)
        meta.meta_ensure(config.meta_schema)
    print(f"Meta tables ready in '{config.meta_schema}'")
    return EXIT_OK


def cmd_run(args: argparse.Namespace) -> int:
    config = load_config(args.config)
    contract = _contract(args, config)
    with ExitStack() as stack:
        data, meta = _adapters(config, args.connection, stack)
        result = run_contract(contract, data, config, batch_id=args.batch_id, where=args.where,
                              objects=args.object or None, pipeline=args.pipeline, stage=args.stage,
                              send_notifications=not args.no_notify, meta=meta, window=args.window,
                              grace=args.grace, sla=not args.no_sla, mode=args.mode,
                              max_classification=args.max_classification)
    _print(result.to_dict() if args.json else result.summary(), args.json)
    return EXIT_FAIL if result.blocks(args.fail_on_warn) else EXIT_OK


def cmd_generate(args: argparse.Namespace) -> int:
    from .generate import generate_contract, to_yaml

    config = load_config(args.config)
    with ExitStack() as stack:
        data = stack.enter_context(get_adapter(config.connection(args.connection)))
        doc = generate_contract(data, args.object, contract_id=args.id, name=args.name, profile=not args.no_profile,
                                where=args.where, max_values=args.max_values, domain=args.domain,
                                owner=args.owner)
        rows = data.count(args.object, args.where) if not args.no_profile else None
    text = to_yaml(doc, args.object, rows)
    target: Path | None = Path(args.output) if args.output else None
    if target is None and not args.stdout and not config.contracts.get("git"):
        folder = Path(str(config.contracts.get("path", "contracts")))
        folder = folder if folder.is_absolute() else config.base_dir / folder
        if folder.is_dir():
            target = folder / f"{doc['id']}.odcs.yaml"
    if target is None or str(target) == "-":
        print(text, end="")
        return EXIT_OK
    if target.exists() and not args.force:
        print(f"error: {target} exists; use --force to overwrite or --output for another file", file=sys.stderr)
        return EXIT_USAGE
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")
    props = doc["schema"][0]["properties"]
    print(f"Wrote {target} ({len(props)} columns"
          + (f", {rows} rows profiled" if rows is not None else "") + ")\n"
          "Review it, then: odcr lint && odcr run --contract-id " + doc["id"])
    return EXIT_OK


def cmd_watch(args: argparse.Namespace) -> int:
    from .watch import watch

    config = load_config(args.config)
    contract = _contract(args, config)
    failed = 0

    def report(event: Any) -> None:
        nonlocal failed
        failed += event.result.status == "fail"
        print(f"{event.result.status.upper():<5} {event.object_name} batch={event.batch_id}")

    with ExitStack() as stack:
        data, meta = _adapters(config, args.connection, stack)
        print(f"Watching {contract.id} on '{args.connection}'" + ("" if args.once else f" every {args.interval}s"))
        watch(contract, data, config, interval=args.interval, on_event=report, max_cycles=1 if args.once else None,
              batch_column=args.batch_column, meta=meta, pipeline=args.pipeline,
              send_notifications=not args.no_notify)
    return EXIT_FAIL if failed else EXIT_OK


def cmd_reconcile(args: argparse.Namespace) -> int:
    config = load_config(args.config)
    recon = load_reconciliation(args.spec)
    src_name = args.source or recon.source.connection
    tgt_name = args.target or recon.target.connection
    if not src_name or not tgt_name:
        raise ConfigError("source and target connections are required (in the spec or via --source/--target)")
    contacts = load_contract(args.contract).contacts if args.contract else []
    with ExitStack() as stack:
        s = stack.enter_context(get_adapter(config.connection(src_name)))
        t = stack.enter_context(get_adapter(config.connection(tgt_name)))
        meta = stack.enter_context(get_adapter(config.connection(config.meta_connection))) \
            if config.meta_connection else t
        result = run_reconciliation(recon, s, t, config, batch_id=args.batch_id, pipeline=args.pipeline,
                                    contacts=contacts, send_notifications=not args.no_notify, meta=meta)
    if args.json:
        _print({"run_id": result.run_id, "recon_id": result.recon_id, "status": result.status,
                "batch_id": result.batch_id, "results": [r.__dict__ for r in result.results]}, True)
    else:
        print(result.summary())
    return EXIT_OK if result.passed else EXIT_FAIL


def cmd_checkpoint(args: argparse.Namespace) -> int:
    config = load_config(args.config)
    with ExitStack() as stack:
        data, meta = _adapters(config, args.connection, stack)
        event_id = checkpoint(data, pipeline=args.pipeline, stage=args.stage, batch_id=args.batch_id,
                              row_count=args.rows, object_name=args.object, where=args.where, mode=args.mode,
                              status=args.status, config=config, meta=meta)
    print(f"checkpoint {event_id}: {args.pipeline}/{args.stage} batch={args.batch_id}")
    return EXIT_OK


def cmd_trace(args: argparse.Namespace) -> int:
    config = load_config(args.config)
    with ExitStack() as stack:
        _, meta = _adapters(config, args.connection, stack)
        steps = trace(meta, pipeline=args.pipeline, batch_id=args.batch_id, config=config, tolerance=args.tolerance)
    if args.json:
        _print([s.__dict__ for s in steps], True)
    else:
        if not steps:
            print(f"No events for pipeline '{args.pipeline}' batch '{args.batch_id}'")
        for s in steps:
            change = "" if s.change is None else f" ({s.change:+d})"
            flag = f"  <-- {s.flag}" if s.flag else ""
            print(f"{s.stage:<12} {str(s.row_count):>10} rows{change:<10} {s.mode:<10} {s.status:<6} "
                  f"{s.object_name or ''}{flag}")
    return EXIT_FAIL if any(s.flag for s in steps) else EXIT_OK


def cmd_history(args: argparse.Namespace) -> int:
    config = load_config(args.config)
    cols = ["started_at", "contract_id", "contract_version", "object_name", "batch_id", "status", "rows_checked",
            "checks_failed", "checks_warned"]
    with ExitStack() as stack:
        _, meta = _adapters(config, args.connection, stack)
        meta.meta_ensure(config.meta_schema)
        rows = meta.meta_select(config.meta_schema, "validation_runs", cols,
                                {"contract_id": args.contract_id} if args.contract_id else None,
                                order_by="started_at", limit=args.limit)
    if args.json:
        _print(rows, True)
    else:
        for r in rows:
            print(f"{r['started_at']}  {r['contract_id']} v{r['contract_version']}  {r['object_name']}  "
                  f"batch={r['batch_id']}  {str(r['status']).upper():<4}  rows={r['rows_checked']} "
                  f"failed={r['checks_failed']} warned={r['checks_warned']}")
    return EXIT_OK


# ---------------------------------------------------------------------------------------- parser
def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="odcr", description="Open Data Contract Runtime: enforce ODCS data contracts "
                                "where data lands, reconcile source and target, trace batches end to end.")
    p.add_argument("--version", action="version", version=f"odcr {__version__}")
    sub = p.add_subparsers(dest="command", required=True, metavar="<command>")

    def common(sp: argparse.ArgumentParser, connection: bool = True) -> None:
        sp.add_argument("--config", "-c", help="config file (default: ./odcr.yaml)")
        if connection:
            sp.add_argument("--connection", "-C", default="main", help="connection name from the config (default: main)")
        sp.add_argument("--json", action="store_true", help="machine-readable output")

    def repo_args(sp: argparse.ArgumentParser) -> None:
        sp.add_argument("--contracts", help="contract repository: a folder or a Git URL (GitHub, Azure DevOps, "
                                            "GitLab, ...); default: odcr.yaml or $ODCR_CONTRACTS")
        sp.add_argument("--contracts-ref", help="branch or tag of a Git contract repository (default: main)")

    def contract_args(sp: argparse.ArgumentParser) -> None:
        sp.add_argument("contract", nargs="?", help="contract file (or use --contract-id / --for-object)")
        sp.add_argument("--contract-id", help="contract id in the contract repository")
        sp.add_argument("--for-object", help="find the contract describing this table / collection / path")
        repo_args(sp)

    sp = sub.add_parser("init", help="create a new odcr project (like dbt init)")
    sp.add_argument("directory", nargs="?", help="folder to create (default: a new folder named after the project)")
    sp.add_argument("--adapter", "-a", help="platform, e.g. postgres, snowflake, databricks (see: odcr adapters)")
    sp.add_argument("--name", help="project name (default: the directory name)")
    sp.add_argument("--meta-schema", default="odcr_meta")
    sp.add_argument("--alerts", default="email", choices=["slack", "teams", "email", "none"],
                    help="platform team alert channel")
    sp.add_argument("--alerts-email", help="platform team email address")
    sp.add_argument("--mail", choices=["smtp-relay", "microsoft365", "aws-ses", "smtp", "gmail"],
                    help="how email is sent (default asks; smtp-relay with --no-input)")
    sp.add_argument("--mail-from", help="sender address for email alerts")
    sp.add_argument("--no-input", action="store_true", help="do not ask questions; use the options and defaults")
    sp.add_argument("--force", action="store_true", help="write into a non-empty directory")
    sp.set_defaults(func=cmd_init)

    sp = sub.add_parser("destroy",
                        help="delete a project created by odcr init (asks for confirmation)")
    sp.add_argument("directory", nargs="?", help="project folder (default: the current folder)")
    sp.add_argument("--yes", "-y", action="store_true", help="do not ask for confirmation")
    sp.set_defaults(func=cmd_destroy)

    sp = sub.add_parser("secret", help="store a password or token in the OS keychain (no plain-text secrets)")
    sp.add_argument("action", choices=["set", "delete", "check"])
    sp.add_argument("name", help="secret name, used in odcr.yaml as ${keyring:NAME}")
    sp.add_argument("--stdin", action="store_true", help="read the value from standard input (for automation)")
    sp.set_defaults(func=cmd_secret)

    sp = sub.add_parser("adapters", help="list supported platforms and how to install each")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(func=cmd_adapters)

    sp = sub.add_parser("doctor", help="check a connection, its driver, the meta tables and the contracts")
    common(sp)
    repo_args(sp)
    sp.set_defaults(func=cmd_doctor)

    sp = sub.add_parser("seed", help="load the sample orders data into a connection")
    common(sp)
    sp.add_argument("--table", help="target table / collection / file path (default: orders)")
    sp.set_defaults(func=cmd_seed)

    sp = sub.add_parser("generate", help="write a first contract for an existing table, collection, file or topic")
    sp.add_argument("object", help="table (schema.table), collection, file path / glob or topic")
    common(sp)
    sp.add_argument("--id", help="contract id (default: from the object name)")
    sp.add_argument("--name", help="contract name")
    sp.add_argument("--domain", help="business domain")
    sp.add_argument("--owner", help="owner team or person")
    sp.add_argument("--output", "-o", help="file to write (default: the contracts folder; '-' prints it)")
    sp.add_argument("--stdout", action="store_true", help="print the contract instead of writing a file")
    sp.add_argument("--force", action="store_true", help="overwrite an existing file")
    sp.add_argument("--where", help="profile only these rows (a recent batch), SQL or JSON for MongoDB")
    sp.add_argument("--no-profile", action="store_true", help="schema only: do not read the data")
    sp.add_argument("--max-values", type=int, default=10, help="largest value list to suggest (default 10)")
    sp.set_defaults(func=cmd_generate)

    sp = sub.add_parser("lint", help="validate contract files or folders (default: the contract repository)")
    sp.add_argument("paths", nargs="*")
    sp.add_argument("--config", "-c")
    repo_args(sp)
    sp.add_argument("--datacontract-cli", action="store_true", help="also run `datacontract lint` if installed")
    sp.set_defaults(func=cmd_lint)

    sp = sub.add_parser("diff", help="breaking changes between two versions of a contract (for CI)")
    sp.add_argument("paths", nargs="*", help="OLD NEW, or contract files / folders with --base")
    sp.add_argument("--base", metavar="REF", help="compare with the same files at this Git ref, e.g. origin/main")
    sp.add_argument("--config", "-c")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(func=cmd_diff)

    sp = sub.add_parser("contracts", help="list the contracts in the contract repository")
    common(sp, connection=False)
    repo_args(sp)
    sp.set_defaults(func=cmd_contracts)

    sp = sub.add_parser("meta-init", help="create the meta schema and tables")
    common(sp)
    sp.set_defaults(func=cmd_meta_init)

    sp = sub.add_parser("run", help="check a table, file or batch against its contract")
    contract_args(sp)
    common(sp)
    sp.add_argument("--batch-id", help="id of the batch / micro-batch / CDC transaction / file")
    sp.add_argument("--where", help="filter selecting the batch: SQL, or JSON for MongoDB")
    sp.add_argument("--object", action="append", help="only check this schema object (repeatable)")
    sp.add_argument("--pipeline", help="pipeline name, to record an end-to-end checkpoint")
    sp.add_argument("--stage", help="stage name for the checkpoint, e.g. landing, bronze, gold")
    sp.add_argument("--window", help="check an event-time window instead of a batch: COLUMN:START[/LENGTH], "
                                     "e.g. order_date:2026-11-27 (one day) or event_ts:2026-11-27T10:00/1h")
    sp.add_argument("--grace", help="time late data may still arrive after the window, e.g. 2h; until then "
                                    "failed completeness checks are warnings")
    sp.add_argument("--no-sla", action="store_true", help="skip freshness / retention checks (slaProperties)")
    sp.add_argument("--mode", choices=["enforce", "observe"],
                    help="observe: report and alert, never stop the pipeline (default: from the contract and the "
                         "environment policy)")
    sp.add_argument("--max-classification", metavar="LEVEL",
                    help="the data is shared with an audience: fail on columns classified above LEVEL, e.g. internal "
                         "(default: the contract's odcr.maxClassification)")
    sp.add_argument("--fail-on-warn", action="store_true", help="exit 1 on warnings too")
    sp.add_argument("--no-notify", action="store_true")
    sp.set_defaults(func=cmd_run)

    sp = sub.add_parser("watch", help="check every new file or batch the moment it lands")
    contract_args(sp)
    common(sp)
    sp.add_argument("--batch-column", help="column identifying a batch in a table (e.g. load_id)")
    sp.add_argument("--interval", type=float, default=60.0, help="seconds between polls (default 60)")
    sp.add_argument("--once", action="store_true", help="check what is new, then exit (for schedulers)")
    sp.add_argument("--pipeline", help="pipeline name (default: watch:<contract id>)")
    sp.add_argument("--no-notify", action="store_true")
    sp.set_defaults(func=cmd_watch)

    sp = sub.add_parser("reconcile", help="compare source and target for a batch")
    sp.add_argument("spec")
    common(sp, connection=False)
    sp.add_argument("--source", help="override source connection")
    sp.add_argument("--target", help="override target connection")
    sp.add_argument("--batch-id")
    sp.add_argument("--pipeline")
    sp.add_argument("--contract", help="contract file, to notify its source team")
    sp.add_argument("--no-notify", action="store_true")
    sp.set_defaults(func=cmd_reconcile)

    sp = sub.add_parser("checkpoint", help="record that a stage processed a batch")
    common(sp)
    sp.add_argument("--pipeline", required=True)
    sp.add_argument("--stage", required=True)
    sp.add_argument("--batch-id", required=True)
    sp.add_argument("--rows", type=int, help="row count (otherwise counted from --object)")
    sp.add_argument("--object", help="table / collection / path to count rows from")
    sp.add_argument("--where")
    sp.add_argument("--mode", default="batch", choices=["batch", "streaming", "cdc", "queue", "microbatch"])
    sp.add_argument("--status", default="ok")
    sp.set_defaults(func=cmd_checkpoint)

    sp = sub.add_parser("trace", help="show a batch's journey through every stage")
    common(sp)
    sp.add_argument("--pipeline", required=True)
    sp.add_argument("--batch-id", required=True)
    sp.add_argument("--tolerance", type=int, default=0, help="allowed row change between stages")
    sp.set_defaults(func=cmd_trace)

    sp = sub.add_parser("history", help="recent validation runs")
    common(sp)
    sp.add_argument("--contract-id")
    sp.add_argument("--limit", type=int, default=20)
    sp.set_defaults(func=cmd_history)
    return p


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8")  # Windows consoles
        except Exception:  # noqa: BLE001
            pass
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except (ContractError, ConfigError, FileExistsError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        for prob in getattr(exc, "problems", []) or []:
            print(f"  - {prob}", file=sys.stderr)
        return EXIT_USAGE
    except ImportError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_USAGE


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
