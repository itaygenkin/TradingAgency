from unittest.mock import Mock, patch

import pytest

from src.trading_agency.application.audit_service import PerformanceValidator
from src.trading_agency.domain.models import (
    MarketPerformance,
    PerformanceEvaluationContent,
    Prediction,
)


@pytest.fixture
def validation_inputs():
    prediction = Prediction(
        ticker="^GSPC",
        prev_close_price=6100.0,
        pre_market_price=6110.0,
        predicted_move="Bullish",
    )
    actual_performance = MarketPerformance(
        ticker="^GSPC",
        open=6112.0,
        close=6120.0,
        actual_change_pct=0.13,
    )
    return prediction, actual_performance


def make_validator(response):
    mock_llm = Mock()
    mock_llm.invoke.return_value = response

    with patch("src.trading_agency.application.audit_service.get_analysis_model") as model_factory:
        model_factory.return_value = mock_llm
        validator = PerformanceValidator()

    model_factory.assert_called_once_with(PerformanceEvaluationContent)
    return validator, mock_llm


def test_evaluate_parses_structured_response(validation_inputs):
    prediction, actual_performance = validation_inputs
    validator, mock_llm = make_validator(
        {
            "raw": Mock(),
            "parsed": {"is_correct": True, "confidence_score": 87},
            "parsing_error": None,
        }
    )

    result = validator.evaluate(prediction, actual_performance)

    assert result.is_success()
    assert result.value.is_correct is True
    assert result.value.confidence_score == 87
    mock_llm.invoke.assert_called_once()


@pytest.mark.parametrize(
    "response",
    [
        pytest.param(
            {"raw": Mock(), "parsed": None, "parsing_error": ValueError("invalid output")},
            id="llm-parse-error",
        ),
        pytest.param(
            {"raw": Mock(), "parsed": None, "parsing_error": None},
            id="missing-parsed-value",
        ),
        pytest.param(
            {
                "raw": Mock(),
                "parsed": {"is_correct": True, "confidence_score": 101},
                "parsing_error": None,
            },
            id="confidence-out-of-range",
        ),
        pytest.param(None, id="unexpected-response-shape"),
    ],
)
def test_evaluate_returns_failure_for_invalid_structured_response(response, validation_inputs):
    prediction, actual_performance = validation_inputs
    validator, _ = make_validator(response)

    result = validator.evaluate(prediction, actual_performance)

    assert not result.is_success()
    assert result.msg == "Failed to evaluate performance"
