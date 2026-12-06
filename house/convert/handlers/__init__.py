from house.convert.graph import TraversionGraph
from house.convert.handlers import (
    archives_comics,
    cgbi,
    config_data,
    documents,
    icns_cur_ani,
    image_pillow,
    media_ffmpeg,
    nbt_handler,
    piskel_rpgmvp,
    qoi,
    raw_fallback,
    rgba_raw,
    sqlite_handler,
    text_codecs,
)


def build_graph() -> TraversionGraph:
    graph = TraversionGraph()
    for mod in (
        image_pillow,
        media_ffmpeg,
        qoi,
        cgbi,
        icns_cur_ani,
        rgba_raw,
        piskel_rpgmvp,
        config_data,
        text_codecs,
        sqlite_handler,
        nbt_handler,
        archives_comics,
        documents,
        raw_fallback,
    ):
        mod.register(graph)
    return graph
