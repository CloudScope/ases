.PHONY: help install test run serve build-lambda tf-init tf-plan tf-apply tf-destroy deploy clean

PYTHON ?= python3
TF_DIR := infra/terraform

help: ## Show this help
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | \
	  awk 'BEGIN {FS = ":.*?## "}; {printf "\033[36m%-16s\033[0m %s\n", $$1, $$2}'

install: ## Install dev + runtime deps into the active environment
	$(PYTHON) -m pip install -r requirements.txt pytest

test: ## Run the platform test suite
	$(PYTHON) -m pytest tests -q

run: ## Run a scenario locally (SCENARIO=greenfield|brownfield|ambiguous)
	$(PYTHON) -m ases.cli run $(or $(SCENARIO),greenfield)

serve: ## Serve the dashboard + API locally on :8080
	$(PYTHON) -m ases.cli serve

build-lambda: ## Build the Lambda deployment package into build/lambda
	bash scripts/build_lambda.sh

tf-init: ## terraform init
	cd $(TF_DIR) && terraform init

tf-plan: build-lambda ## terraform plan (builds the package first)
	cd $(TF_DIR) && terraform plan

tf-apply: build-lambda ## terraform apply (builds the package first)
	cd $(TF_DIR) && terraform apply

deploy: build-lambda ## Build + apply (one command, auto-approve)
	cd $(TF_DIR) && terraform apply -auto-approve

tf-destroy: ## Tear down all AWS resources
	cd $(TF_DIR) && terraform destroy

clean: ## Remove local build + run artifacts
	rm -rf build runs workspace .pytest_cache
	find . -type d -name __pycache__ -prune -exec rm -rf {} + 2>/dev/null || true
