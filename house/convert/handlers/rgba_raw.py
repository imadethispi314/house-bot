import io
import math
import numpy as np
from PIL import Image

from house.config import UserError
from house.convert.graph import ConvertContext, TraversionGraph


def convert_rgba(data: bytes, src: str, dst: str, ctx: ConvertContext) -> bytes:
    if src == "png" and dst == "rgba":
        img = Image.open(io.BytesIO(data)).convert("RGBA")
        return img.tobytes()

    if src == "png" and dst == "rgb":
        img = Image.open(io.BytesIO(data)).convert("RGB")
        return img.tobytes()

    if src == "rgb":
        if len(data) % 3 != 0:
            raise UserError("Invalid RGB file size; not a whole number of pixels.")
        arr = np.frombuffer(data, dtype=np.uint8).reshape(-1, 3)
        if dst == "rgba":
            alpha = np.full((arr.shape[0], 1), 255, dtype=np.uint8)
            return np.hstack((arr, alpha)).tobytes()
        if dst == "png":
            side = math.ceil(math.sqrt(arr.shape[0]))
            padded = np.zeros((side * side, 3), dtype=np.uint8)
            padded[: arr.shape[0]] = arr
            img = Image.fromarray(padded.reshape(side, side, 3), mode="RGB")
            buf = io.BytesIO()
            img.save(buf, format="PNG")
            return buf.getvalue()

    if src == "rgba":
        if len(data) % 4 != 0:
            raise UserError("Invalid RGBA file size; not a whole number of pixels.")
        arr = np.frombuffer(data, dtype=np.uint8).reshape(-1, 4)
        if dst == "rgb":
            return arr[:, :3].tobytes()
        if dst == "png":
            side = math.ceil(math.sqrt(arr.shape[0]))
            padded = np.zeros((side * side, 4), dtype=np.uint8)
            padded[: arr.shape[0]] = arr
            img = Image.fromarray(padded.reshape(side, side, 4), mode="RGBA")
            buf = io.BytesIO()
            img.save(buf, format="PNG")
            return buf.getvalue()

    raise UserError(f"Unsupported raw pixel conversion: {src} -> {dst}")


def register(graph: TraversionGraph) -> None:
    graph.add_pair("png", "rgba", "rgba", convert_rgba, lossless=True)
    graph.add_pair("png", "rgb", "rgba", convert_rgba, lossless=False)
    graph.add_pair("rgb", "rgba", "rgba", convert_rgba, lossless=True)
    graph.add_pair("rgba", "rgb", "rgba", convert_rgba, lossless=False)
    graph.add_pair("rgba", "png", "rgba", convert_rgba, lossless=True)
    graph.add_pair("rgb", "png", "rgba", convert_rgba, lossless=True)
