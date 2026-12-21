"""The rework-score SageMaker Pipeline, written as the JSON SageMaker actually stores.

We build the definition with plain Python dicts instead of the SageMaker Python SDK:
the SDK's v2 is being deprecated and v3 reorganised its pipeline API, while this JSON
format ("Version": "2020-12-01") is what both produce and what the service reads.
Writing it directly keeps the dependency to boto3 and makes every setting visible.

Steps:  Prepare -> Train -> Evaluate -> GateCheck --passed--> Register (PendingManualApproval)
                                                  \\--failed--> NotBetterThanRule (Fail)
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from ml.features import feature_set_id  # noqa: E402

XGB_VERSION = "3.0-5"
# Account that hosts SageMaker's built-in algorithm images in ca-central-1
# (from sagemaker.image_uris.retrieve("xgboost", "ca-central-1", "3.0-5")).
IMAGE_ACCOUNTS = {"ca-central-1": "341280168497"}

HYPERPARAMETERS = {
    "objective": "binary:logistic",
    "eval_metric": "aucpr",
    "max_depth": "3",
    "eta": "0.05",
    "subsample": "0.8",
    "colsample_bytree": "0.8",
    "min_child_weight": "5",
    "num_round": "1000",
    "early_stopping_rounds": "50",
    "seed": "7",
}
INSTANCE = "ml.m5.large"
PROC = "/opt/ml/processing"


def image_uri(region: str) -> str:
    return f"{IMAGE_ACCOUNTS[region]}.dkr.ecr.{region}.amazonaws.com/sagemaker-xgboost:{XGB_VERSION}"


def _run_path(bucket: str, *parts: str) -> dict:
    """s3://bucket/runs/<execution id>/<parts...>, resolved when the pipeline runs."""
    return {"Std:Join": {"On": "/", "Values": ["s3:/", bucket, "runs", {"Get": "Execution.PipelineExecutionId"}, *parts]}}


def _input(name: str, s3_uri, local: str) -> dict:
    return {"InputName": name, "AppManaged": False, "S3Input": {
        "S3Uri": s3_uri, "LocalPath": local, "S3DataType": "S3Prefix", "S3InputMode": "File",
        "S3DataDistributionType": "FullyReplicated", "S3CompressionType": "None"}}


def _output(name: str, bucket: str, step: str) -> dict:
    return {"OutputName": name, "AppManaged": False, "S3Output": {
        "S3Uri": _run_path(bucket, step, name), "LocalPath": f"{PROC}/{name}", "S3UploadMode": "EndOfJob"}}


def _processing(name, script, inputs, outputs, *, image, role, code_uri) -> dict:
    return {"Name": name, "Type": "Processing", "Arguments": {
        "ProcessingResources": {"ClusterConfig": {"InstanceType": INSTANCE, "InstanceCount": 1, "VolumeSizeInGB": 10}},
        "AppSpecification": {"ImageUri": image, "ContainerEntrypoint": ["python3", f"{PROC}/input/code/{script}"]},
        "RoleArn": role,
        "ProcessingInputs": [*inputs, _input("code", code_uri, f"{PROC}/input/code")],
        "ProcessingOutputConfig": {"Outputs": outputs},
        "StoppingCondition": {"MaxRuntimeInSeconds": 1800},
    }}


def build_definition(*, region: str, role_arn: str, bucket: str, code_uri: str, model_package_group: str) -> dict:
    image = image_uri(region)
    prep_out = lambda o: {"Get": f"Steps.Prepare.ProcessingOutputConfig.Outputs['{o}'].S3Output.S3Uri"}  # noqa: E731
    model_artifact = {"Get": "Steps.Train.ModelArtifacts.S3ModelArtifacts"}

    prepare = _processing(
        "Prepare", "prepare.py",
        [_input("history", {"Get": "Parameters.InputData"}, f"{PROC}/input")],
        [_output(o, bucket, "Prepare") for o in ("train", "validation", "holdout")],
        image=image, role=role_arn, code_uri=code_uri)

    train = {"Name": "Train", "Type": "Training", "Arguments": {
        "AlgorithmSpecification": {"TrainingImage": image, "TrainingInputMode": "File"},
        "RoleArn": role_arn,
        "HyperParameters": HYPERPARAMETERS,
        "InputDataConfig": [
            {"ChannelName": ch, "ContentType": "text/csv", "DataSource": {"S3DataSource": {
                "S3DataType": "S3Prefix", "S3Uri": prep_out(ch), "S3DataDistributionType": "FullyReplicated"}}}
            for ch in ("train", "validation")],
        "OutputDataConfig": {"S3OutputPath": f"s3://{bucket}/models"},
        "ResourceConfig": {"InstanceType": INSTANCE, "InstanceCount": 1, "VolumeSizeInGB": 10},
        "StoppingCondition": {"MaxRuntimeInSeconds": 1800},
    }}

    evaluate = _processing(
        "Evaluate", "evaluate.py",
        [_input("model", model_artifact, f"{PROC}/model"), _input("holdout", prep_out("holdout"), f"{PROC}/holdout")],
        [_output("evaluation", bucket, "Evaluate")],
        image=image, role=role_arn, code_uri=code_uri)
    evaluate["PropertyFiles"] = [{"PropertyFileName": "Evaluation", "OutputName": "evaluation", "FilePath": "evaluation.json"}]

    register = {"Name": "Register", "Type": "RegisterModel", "Arguments": {
        "ModelPackageGroupName": model_package_group,
        "ModelApprovalStatus": "PendingManualApproval",
        "ModelPackageDescription": "Rework score for review-queue ORDER only (ADR-0003). Not a coverage decision.",
        "InferenceSpecification": {
            "Containers": [{"Image": image, "ModelDataUrl": model_artifact}],
            "SupportedContentTypes": ["text/csv"],
            "SupportedResponseMIMETypes": ["text/csv"],
            "SupportedTransformInstanceTypes": [INSTANCE],
        },
        "ModelMetrics": {"ModelQuality": {"Statistics": {
            "ContentType": "application/json",
            "S3Uri": _run_path(bucket, "Evaluate", "evaluation", "evaluation.json")}}},
        "CustomerMetadataProperties": {"code_uri": code_uri, "selection_metric": "precision_at_20pct",
                                       "feature_set": feature_set_id()},
    }}

    fail = {"Name": "NotBetterThanRule", "Type": "Fail", "Arguments": {
        "ErrorMessage": "Model did not beat the rule baseline on validation precision@20% and test PR-AUC; not registered."}}

    gate = {"Name": "GateCheck", "Type": "Condition", "Arguments": {
        "Conditions": [{"Type": "Equals", "LeftValue": {"Std:JsonGet": {
            "PropertyFile": {"Get": "Steps.Evaluate.PropertyFiles.Evaluation"}, "Path": "gate.passed"}},
            "RightValue": 1}],
        "IfSteps": [register], "ElseSteps": [fail]}}

    return {
        "Version": "2020-12-01",
        "Metadata": {},
        "Parameters": [{"Name": "InputData", "Type": "String",
                        "DefaultValue": f"s3://{bucket}/data/claims_history.csv"}],
        "Steps": [prepare, train, evaluate, gate],
    }


if __name__ == "__main__":  # print an example definition
    print(json.dumps(build_definition(region="ca-central-1", role_arn="arn:aws:iam::123456789012:role/example",
                                      bucket="example-bucket", code_uri="s3://example-bucket/code/abc/",
                                      model_package_group="claims-rework-score"), indent=2))
