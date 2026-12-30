"""What a command refuses with."""


class StockError(Exception):
    """A refusal, its message said to the person as it is."""


class UnknownItem(StockError):
    def __init__(self, code: str):
        super().__init__(f"no item {code}")
        self.code = code


class DataError(StockError):
    """The data file cannot be read as stock data."""
