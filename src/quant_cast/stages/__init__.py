from .s1_parse import run as s1_parse
from .s2_script_storyboard import run as s2_storyboard
from .s3_assets import run as s3_assets
from .s5_tts_subtitle import run as s5_tts
from .s6_compose import run as s6_compose
from .s7_qc import run as s7_qc
from .s8_publish import run as s8_publish

REGISTRY = {
    "s1_parse": s1_parse,
    "s2_storyboard": s2_storyboard,
    "s3_assets": s3_assets,
    "s5_tts": s5_tts,
    "s6_compose": s6_compose,
    "s7_qc": s7_qc,
    "s8_publish": s8_publish,
}
