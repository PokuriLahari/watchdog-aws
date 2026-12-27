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
