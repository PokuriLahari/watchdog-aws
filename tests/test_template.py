"""Regression tests for template.yaml YAML safety."""

from pathlib import Path

import yaml

_TEMPLATE_PATH = Path(__file__).resolve().parents[1] / "template.yaml"


class CfnLoader(yaml.SafeLoader):
    """SafeLoader subclass that resolves CloudFormation short-form tags."""


def _cfn_tag(loader, tag_suffix, node):
    """Return plain Python values for !Ref/!Sub/!GetAtt style tags."""
    if isinstance(node, yaml.ScalarNode):
        return loader.construct_scalar(node)
    if isinstance(node, yaml.SequenceNode):
        return loader.construct_sequence(node)
    return loader.construct_mapping(node)


yaml.add_multi_constructor("!", _cfn_tag, Loader=CfnLoader)


def load_template() -> dict:
    """Load template.yaml with CloudFormation tags resolved."""
    with _TEMPLATE_PATH.open(encoding="utf-8") as handle:
        return yaml.load(handle, Loader=CfnLoader)


def test_schedule_flexible_time_window_mode_is_quoted_off():
    mode = (
        load_template()["Resources"]["MonitorFunction"]["Properties"]
        ["Events"]["MonitorSchedule"]["Properties"]["FlexibleTimeWindow"]
        ["Mode"]
    )
    assert isinstance(mode, str)
    assert mode == "OFF"


def test_parameter_allowed_values_are_strings():
    for parameter in load_template()["Parameters"].values():
        allowed = parameter.get("AllowedValues")
        if allowed is not None:
            assert allowed
            assert all(isinstance(value, str) for value in allowed)


def test_api_parameters_have_expected_defaults():
    params = load_template()["Parameters"]
    assert params["ApiThrottleRateLimit"]["Default"] == 2
    assert params["ApiThrottleBurstLimit"]["Default"] == 5
    assert params["ApiDailyQuotaLimit"]["Default"] == 500


def test_api_requires_key_and_configures_usage_plan_without_hardcoded_value():
    template = load_template()
    raw_text = _TEMPLATE_PATH.read_text(encoding="utf-8")
    api_props = template["Resources"]["WatchDogApi"]["Properties"]
    assert api_props["Auth"]["ApiKeyRequired"] is True
    usage_plan = api_props["Auth"]["UsagePlan"]
    assert usage_plan["CreateUsagePlan"] == "PER_API"
    assert usage_plan["Throttle"]["RateLimit"] == "ApiThrottleRateLimit"
    assert usage_plan["Throttle"]["BurstLimit"] == "ApiThrottleBurstLimit"
    assert usage_plan["Quota"]["Limit"] == "ApiDailyQuotaLimit"
    assert usage_plan["Quota"]["Period"] == "DAY"
    assert isinstance(usage_plan["CreateUsagePlan"], str)
    assert isinstance(usage_plan["Quota"]["Period"], str)

    for resource in template["Resources"].values():
        if resource.get("Type") == "AWS::ApiGateway::ApiKey":
            assert "Value" not in resource.get("Properties", {})
    assert "ApiKeyValue" not in template.get("Outputs", {})
    assert "x-api-key" not in raw_text.lower()


def test_api_function_has_separate_least_privilege_iam_and_routes():
    resources = load_template()["Resources"]
    api_fn = resources["ApiFunction"]["Properties"]
    assert list(api_fn["Environment"]["Variables"].keys()) == ["TABLE_NAME"]

    statements = api_fn["Policies"][0]["Statement"]
    assert len(statements) == 1
    stmt = statements[0]
    assert stmt["Effect"] == "Allow"
    assert set(stmt["Action"]) == {
        "dynamodb:GetItem",
        "dynamodb:PutItem",
        "dynamodb:DeleteItem",
        "dynamodb:Query",
    }
    assert stmt["Resource"] == "MonitorTable.Arn"

    routes = {
        (ev["Properties"]["Method"], ev["Properties"]["Path"])
        for ev in api_fn["Events"].values()
        if ev["Type"] == "Api"
    }
    assert routes == {
        ("POST", "/sites"),
        ("GET", "/sites"),
        ("GET", "/sites/{id}/history"),
        ("DELETE", "/sites/{id}"),
    }
    assert all(isinstance(method, str) for method, _ in routes)
