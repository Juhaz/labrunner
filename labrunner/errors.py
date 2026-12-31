class LabError(Exception):
    """Report a failure without including request credentials or upstream bodies."""

    def __init__(self, code: str, message: str, status: int | None = None):
        super().__init__(message)
        self.code = code
        self.status = status
