class AppError(Exception):
    """An error whose message is safe to show to the user."""

    def __init__(self, status: int, message: str, code: str = "error"):
        super().__init__(message)
        self.status = status
        self.message = message
        self.code = code


def not_found(what: str = "Item") -> AppError:
    return AppError(404, f"{what} not found.", "not_found")
