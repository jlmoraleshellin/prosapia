"""The backend contract: a pair of plain functions over whole pandas frames."""

from typing import Callable

import pandas as pd

BackendRead = Callable[[str], pd.DataFrame]
BackendWrite = Callable[[str, pd.DataFrame], None]
Backend = tuple[BackendRead, BackendWrite]
