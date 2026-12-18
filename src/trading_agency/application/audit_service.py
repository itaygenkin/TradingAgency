from src.trading_agency.domain.models import MarketPerformance, PerformanceEvaluationContent, Prediction
from src.trading_agency.domain.result import Result, EvaluationValue, ResultStatus
from src.trading_agency.infrastructure.llm_factory import get_analysis_model
from src.trading_agency.config import VALIDATION_LOG_FILE
from src.trading_agency.utils.logger import get_logger


logger = get_logger("ValidationService", log_file=VALIDATION_LOG_FILE)


class PerformanceValidator:
    def __init__(self):
        self.structured_llm = get_analysis_model(PerformanceEvaluationContent)

    def evaluate(self, prediction: Prediction, actual_data: MarketPerformance) -> Result[EvaluationValue]:
        """
        compares morning predictions with evening reality using the LLM
        :param prediction: Prediction object containing ticker and predicted_move
        :param actual_data: MarketPerformance object containing market data
        :return: a tuple of (is_correct: bool, score: int).
        """
        ticker = prediction.ticker
        logger.info(f"evaluating performance for {ticker}")

        prompt = (
            f"Review the following trading prediction for {ticker}:\n"
            f"- Predicted Move: {prediction.predicted_move}\n"
            f"- Actual Market Open Price: ${actual_data.open}\n"
            f"- Actual Price Change during session: {actual_data.actual_change_pct}%\n\n"
            f"Criteria:\n"
            f"1. Was the direction (Bullish/Bearish/Neutral) correct based on the actual move?\n"
            f"2. Provide a confidence score between 0 and 100 based on accuracy.\n\n"
            f"Return the result using the requested structured fields."
        )

        try:
            response = self.structured_llm.invoke(prompt)
            if not isinstance(response, dict):
                raise ValueError("Unexpected structured LLM response format")
            if response.get("parsing_error") is not None:
                raise ValueError(
                    f"Could not parse structured evaluation: {response['parsing_error']}"
                )
            if response.get("parsed") is None:
                raise ValueError("LLM returned an empty structured evaluation")

            parsed = PerformanceEvaluationContent.model_validate(response["parsed"])

            logger.info(f"audit result for {ticker}: Correct: {parsed.is_correct}, Score: {parsed.confidence_score}")

            return Result(
                status=ResultStatus.SUCCESS,
                value=EvaluationValue(
                    is_correct=parsed.is_correct,
                    confidence_score=parsed.confidence_score,
                ),
            )
        except Exception as e:
            logger.error(f"failed to evaluate performance for {ticker}: {e}")
            # default fallback in case of llm error
            return Result(status=ResultStatus.FAILURE, msg="Failed to evaluate performance")

