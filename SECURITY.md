# Security policy

StreamDojo is a portfolio and demo project. It runs in a development AWS environment (`streamdojo-dev`, eu-west-2).

## Reporting a vulnerability

Please **do not open a public issue** for a security problem.

Report it privately instead: on this repository, go to **Security and quality → Report a vulnerability**
(GitHub's private vulnerability reporting). Include what you found, how to reproduce it, and what it could affect.

You can expect a reply within 7 days. Please give me reasonable time to fix the problem before you share it publicly.

## In scope

- The code in this repository: the Lambda functions (`src/`), the SAM template (`template.yaml`), the
  GitHub Actions workflow and the website (`web/`)
- The deployed StreamDojo site and its API
- ClipSensei's prompts: for example, a lesson transcript, an answer or session notes that make ClipSensei
  ignore its instructions (prompt injection)

## Out of scope

- Attacks that need access to my AWS account or GitHub account
- Denial-of-service or load testing against the deployed site
- Findings from automated scanners without a way to reproduce them

## How this repository is protected

- Deploys use GitHub OIDC: no long-lived AWS keys are stored in GitHub
- Pull requests run checks without any AWS access
- Secret scanning with push protection, Dependabot alerts and security updates, and CodeQL code scanning are on
- Every push is scanned before anything is deployed: Gitleaks (secrets, whole history), Bandit (Python),
  Checkov (the SAM template) and pip-audit (packages). The deploy only runs if these and the tests pass
- Accepted infrastructure findings are listed with their reasons in `.checkov.yaml`
- After each deploy, an OWASP ZAP baseline scan checks the live site
- GitHub Actions are pinned to commit SHAs and kept current by Dependabot
- Learners' answer keys are kept in a separate DynamoDB table that the learner-facing API cannot read
