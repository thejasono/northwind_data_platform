from __future__ import annotations

import re
from pathlib import Path


def check_nginx_template_tls_variables(
    template_text: str,
    nginx_template_file: Path,
    required_nginx_directives: dict[str, str],
) -> list[str]:
    failures: list[str] = []
    for directive, expected_value in required_nginx_directives.items():
        expected_line = f"{directive} {expected_value};"
        if expected_line not in template_text:
            failures.append(
                f"{nginx_template_file}: expected variable-driven directive `{expected_line}`"
            )
    return failures


def check_pgadmin_edge_template(
    edge_template_text: str,
    nginx_edge_template_file: Path,
    required_edge_template_directives: tuple[str, ...],
) -> list[str]:
    failures: list[str] = []
    for directive in required_edge_template_directives:
        if directive not in edge_template_text:
            failures.append(f"{nginx_edge_template_file}: missing `{directive}`")
    if "include /etc/nginx/conf.d/pgadmin_edge_acl.conf;" not in edge_template_text:
        failures.append(f"{nginx_edge_template_file}: missing pgadmin ACL include")

    server_match = re.search(r"server\s*\{(?P<body>.*?)\n\}", edge_template_text, flags=re.S)
    if server_match and "log_format" in server_match.group("body"):
        failures.append(f"{nginx_edge_template_file}: `log_format` is invalid in server context")
    return failures


def check_pgadmin_ingress_template(
    ingress_template_text: str,
    nginx_ingress_template_file: Path,
) -> list[str]:
    failures: list[str] = []
    for var in ("PGADMIN_INGRESS_LISTEN_PORT", "PGADMIN_EDGE_UPSTREAM_HOST", "PGADMIN_EDGE_UPSTREAM_PORT"):
        if f"${{{var}}}" not in ingress_template_text:
            failures.append(f"{nginx_ingress_template_file}: missing `${{{var}}}` placeholder")
        if f"${{{var}:-" in ingress_template_text:
            failures.append(
                f"{nginx_ingress_template_file}: template must not use shell default interpolation (`${{{var}:-...}}`)"
            )
    return failures
