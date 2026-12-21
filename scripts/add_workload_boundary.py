"""One-off edit (Lesson 6C): attach the workload permissions boundary to the four workload roles.
Edits your Terraform files in place; run `terraform fmt` afterwards. Safe to run twice."""
import re
from pathlib import Path

TF = Path(__file__).resolve().parents[1] / "infra" / "terraform"
ROLES = {  # file -> the role's name line (spacing may vary after terraform fmt)
    "agent_runtime.tf": r'name\s*=\s*"\$\{local\.prefix\}-agent-runtime-role"',
    "gateway_iam.tf": r'name\s*=\s*"\$\{local\.prefix\}-gateway-role"',
    "lambda_tools.tf": r'name\s*=\s*"\$\{local\.prefix\}-tools-lambda"',
    "sagemaker_ml.tf": r'name\s*=\s*"claims-agent-dev-sagemaker-ml"',
}
LINE = "  permissions_boundary = aws_iam_policy.workload_boundary.arn\n"
for f, pattern in ROLES.items():
    p = TF / f
    s = p.read_text()
    m = list(re.finditer(rf"^  {pattern}\n", s, flags=re.M))
    assert len(m) == 1, f"{f}: expected one role name line, found {len(m)}"
    end = m[0].end()
    if s[end:].startswith("  permissions_boundary"):
        print(f"{f}: already bounded")
        continue
    p.write_text(s[:end] + LINE + s[end:])
    print(f"{f}: boundary added")
