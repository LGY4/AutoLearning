# Run the backend test suite in isolated groups.
# On Windows, running torch-based and onnxruntime-based tests in a single pytest
# process can crash intermittently; grouping keeps each process small and stable.
#
# Usage (from repo root or backend/):
#   powershell -ExecutionPolicy Bypass -File backend\scripts\run_tests.ps1

$ErrorActionPreference = "Stop"
$backendDir = Split-Path -Parent $PSScriptRoot
Set-Location $backendDir

$py = ".\.venv\Scripts\python.exe"
if (-not (Test-Path $py)) {
    Write-Error "Python venv not found at $py. Create it with `py -3.11 -m venv .venv` and install requirements."
    exit 1
}

$groups = @(
    @(
        "tests\test_agent_endpoints.py",
        "tests\test_learning_misc_endpoints.py",
        "tests\test_vertical_loop.py",
        "tests\test_readiness.py",
        "tests\test_knowledge_governance.py"
    ),
    @(
        "tests\test_model_gateway.py",
        "tests\test_embedding_service.py",
        "tests\test_eval_rag.py",
        "tests\test_rag_tokenize.py",
        "tests\test_langgraph_workflow.py"
    ),
    @(
        "tests\test_resource_library_management.py",
        "tests\test_resource_management_p1.py",
        "tests\test_resource_management_p2.py",
        "tests\test_resource_management_p3.py",
        "tests\test_resource_management_sources.py",
        "tests\test_improvements.py",
        "tests\test_library_assistant.py",
        "tests\test_resource_index.py",
        "tests\test_review.py",
        "tests\test_workflow_listing.py"
    ),
    @(
        "tests\test_file_parser_ocr.py",
        "tests\test_pdf_parse.py",
        "tests\test_tts_local.py",
        "tests\test_video_slide.py",
        "tests\test_digital_human_integration.py"
    )
)

$failedGroups = 0
$index = 0
foreach ($group in $groups) {
    $index += 1
    Write-Host ""
    Write-Host "=== Group $index/$($groups.Count) ===" -ForegroundColor Cyan
    & $py -m pytest -q @group
    if ($LASTEXITCODE -ne 0) {
        $failedGroups += 1
        Write-Host "Group $index FAILED" -ForegroundColor Red
    }
}

Write-Host ""
if ($failedGroups -gt 0) {
    Write-Error "$failedGroups group(s) failed"
    exit 1
}
Write-Host "All $($groups.Count) groups passed." -ForegroundColor Green
