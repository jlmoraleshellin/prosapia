"""The one exception type sapia reports without a traceback."""


class SapiaError(ValueError):
    """A problem sapia anticipated and can explain to the user: bad input, a missing
    file, a scheduler that refused the job.

    ``sapia`` prints it as ``error: <message>`` (plus ``hint: <hint>`` and any
    ``add_note`` notes) and exits 1, without a traceback. Raise it from drivers,
    executors and tool hooks for user-facing problems; any other exception is
    treated as a bug and shown with its traceback.

    A ``ValueError`` so the shared parsers can raise it while callers that skip one
    bad design (``except ValueError``) keep working.
    """

    def __init__(self, message: str, hint: str | None = None):
        super().__init__(message)
        self.hint = hint
