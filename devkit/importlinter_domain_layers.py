"""import-linter contract for AuditCore's logical domain map.

Built-in layer contracts express physical packages.  Spec 177 deliberately does
not move files, so this thin custom contract reads ``DOMAINS.toml`` as the
single source of logical module ownership and checks direct grimp edges.
"""
from __future__ import annotations

from pathlib import Path

from grimp import ImportGraph

from importlinter.application import contract_utils, output
from importlinter.application.contract_utils import AlertLevel
from importlinter.domain import fields
from importlinter.domain.contract import Contract, ContractCheck

from devkit.domain_map import DomainMapError, load_domain_map


class DomainLayersContract(Contract):
    """Higher logical domains may depend on lower ones, never the reverse."""

    type_name = "domain_layers"

    domains_file = fields.StringField()
    root_package = fields.StringField(default="server")
    ignore_imports = fields.SetField(subfield=fields.ImportExpressionField(), required=False)
    unmatched_ignore_imports_alerting = fields.EnumField(AlertLevel, default=AlertLevel.ERROR)

    def check(self, graph: ImportGraph, verbose: bool) -> ContractCheck:
        import_removal = contract_utils.remove_ignored_imports_and_report(
            graph=graph,
            ignore_imports=self.ignore_imports,
            unmatched_alerting=self.unmatched_ignore_imports_alerting,
        )
        try:
            domain_map = load_domain_map(Path(self.domains_file))
        except DomainMapError as exc:
            return ContractCheck(
                kept=False,
                warnings=list(import_removal.warnings),
                ignored_import_count=import_removal.ignored_import_count,
                metadata={"map_error": str(exc), "violations": [], "unassigned": [], "conflicts": {}},
            )

        checked_modules = {
            module
            for module in graph.modules
            if module == self.root_package or module.startswith(self.root_package + ".")
        }
        assignments = domain_map.assign_modules(checked_modules)
        by_module = assignments.by_module
        violations: list[dict[str, str]] = []
        for importer in sorted(graph.modules):
            importer_domain = by_module.get(importer)
            if importer_domain is None:
                continue
            for imported in sorted(graph.find_modules_directly_imported_by(importer)):
                imported_domain = by_module.get(imported)
                if imported not in graph.modules or imported == importer or imported_domain is None:
                    continue
                if imported_domain != importer_domain and domain_map.rank(importer_domain) > domain_map.rank(imported_domain):
                    violations.append(
                        {
                            "importer": importer,
                            "imported": imported,
                            "importer_domain": importer_domain,
                            "imported_domain": imported_domain,
                        }
                    )
        kept = not violations and not assignments.unassigned and not assignments.conflicts
        return ContractCheck(
            kept=kept,
            warnings=list(import_removal.warnings),
            ignored_import_count=import_removal.ignored_import_count,
            metadata={
                "violations": violations,
                "unassigned": list(assignments.unassigned),
                "conflicts": {module: list(matches) for module, matches in sorted(assignments.conflicts.items())},
            },
        )

    def render_broken_contract(self, check: ContractCheck) -> None:
        if check.metadata.get("map_error"):
            output.print_error(check.metadata["map_error"])
            return
        violations = check.metadata.get("violations", [])
        if violations:
            output.print(f"Logical domain violations ({len(violations)} direct imports):")
            output.new_line()
            for item in violations[:80]:
                output.print_error(
                    f"- {item['importer']} ({item['importer_domain']}) -> "
                    f"{item['imported']} ({item['imported_domain']})",
                    bold=False,
                )
            if len(violations) > 80:
                output.print_error(f"- … 其余 {len(violations) - 80} 条省略", bold=False)
            output.new_line()
        unassigned = check.metadata.get("unassigned", [])
        if unassigned:
            output.print("Modules missing from DOMAINS.toml:")
            for module in unassigned[:80]:
                output.print_error(f"- {module}", bold=False)
            if len(unassigned) > 80:
                output.print_error(f"- … 其余 {len(unassigned) - 80} 个省略", bold=False)
            output.new_line()
        conflicts = check.metadata.get("conflicts", {})
        if conflicts:
            output.print("Modules matched by multiple domains:")
            for module, domains in list(conflicts.items())[:40]:
                output.print_error(f"- {module}: {', '.join(domains)}", bold=False)
            output.new_line()
