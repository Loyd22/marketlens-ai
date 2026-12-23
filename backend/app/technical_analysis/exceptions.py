"""Domain-specific exceptions for technical analysis."""


class TechnicalAnalysisError(Exception):
    """Base exception para sa lahat ng technical analysis errors."""


class InvalidAnalysisInputError(TechnicalAnalysisError):
    """Error kapag invalid ang historical candle dataset."""


class InvalidIndicatorConfigError(TechnicalAnalysisError):
    """Error kapag invalid ang indicator configuration."""


class AnalysisLimitExceededError(TechnicalAnalysisError):
    """Error kapag lumampas sa allowed calculation workload."""


class NumericalCalculationError(TechnicalAnalysisError):
    """Error kapag invalid ang mathematical calculation result."""


class InvalidAnalysisSpecError(TechnicalAnalysisError):
    """Error kapag invalid ang analysis range o cutoff."""
