"""Korean words recognised in *input* documents (benchmark prompts, datasheets, port tables).

Everything the harness writes is English. These fragments only widen regexes that read text supplied by the user,
so this is the one module that may contain Korean.
"""

FALLING_EDGE = r"하강\s*에지"
POLARITY_WORDS = r"극성|저활성|고활성"
ACTIVE_LOW = r"극성\s*\|\s*low|저활성"
ACTIVE_HIGH = r"극성\s*\|\s*high|고활성"
ASYNC_RESET = r"비동기\s*(?:fifo|리셋)"
SYNC_RESET = r"동기\s*리셋|리셋\s*동기\s*\|\s*동기"
FIXED_LATENCY = r"고정\s*지연"
PIPELINE = r"파이프라인"
STAGE_PIPELINE = r"(\d+)\s*단\s*파이프라인"
EDGE_DETECT = r"천이\s*감지|에지\s*검출"
COLUMN_DIRECTION = r"방향"
COLUMN_WIDTH = r"폭"
COLUMN_NAME = r"이름|신호"
FIGURE = r"그림"
TABLE = r"표"
