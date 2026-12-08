"""Download a verified copy of a Google pose model: MediaPipe Pose Landmarker or MoveNet."""
import argparse
import hashlib
from io import BytesIO
from pathlib import Path
import tarfile
from tempfile import TemporaryDirectory
from urllib.request import Request, urlopen

MEDIAPIPE = "https://storage.googleapis.com/mediapipe-models/pose_landmarker/pose_landmarker_{0}/float16/1/pose_landmarker_{0}.task"
KAGGLE = "https://www.kaggle.com/api/v1/models/google/movenet/tfLite/singlepose-{}-tflite-int8/1/download"
# Name: (URL, SHA-256, size limit in bytes, file name). Larger models are more accurate and slower.
MODELS = {
    "pose-lite": (MEDIAPIPE.format("lite"), "59929e1d1ee95287735ddd833b19cf4ac46d29bc7afddbbf6753c459690d574a",
                  7_000_000, "pose_landmarker_lite.task"),
    "pose-full": (MEDIAPIPE.format("full"), "5134a3aad27a58b93da0088d431f366da362b44e3ccfbe3462b3827a839011b1",
                  11_000_000, "pose_landmarker_full.task"),
    "pose-heavy": (MEDIAPIPE.format("heavy"), "64437af838a65d18e5ba7a0d39b465540069bc8aae8308de3e318aad31fcbc7b",
                   35_000_000, "pose_landmarker_heavy.task"),
    "lightning": (KAGGLE.format("lightning"), "cd7cc22fa946e5d146a7b98d496853e1923e22828d3972d579973f27f91bb105",
                  3_000_000, "movenet-lightning.tflite"),
    "thunder": (KAGGLE.format("thunder"), "b72fed22707cd6fb94b5a248b9bddb9c062b9f445471b4fa263407cf6d222011",
                7_500_000, "movenet-thunder.tflite"),
}
DATA = Path.home() / ".local/share/wakemove"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--variant", choices=MODELS, default="pose-full")
    parser.add_argument("--output", type=Path, help="Default: ~/.local/share/wakemove/ and the model's file name")
    args = parser.parse_args()
    url, checksum, limit, name = MODELS[args.variant]
    output = args.output or DATA / name
    # Kaggle answers 404 to Python's default User-Agent.
    request = Request(url, headers={"User-Agent": "WakeMove-model-download"})
    with urlopen(request, timeout=60) as response:
        data = response.read(limit + 1_000_000)
    if name.endswith(".tflite"):  # Kaggle serves MoveNet inside a tar.gz archive
        with tarfile.open(fileobj=BytesIO(data), mode="r:gz") as archive:
            member = archive.getmember("4.tflite")
            if not member.isfile() or member.size > limit:
                raise ValueError("Unexpected model member")
            with archive.extractfile(member) as stream:
                data = stream.read()
    if hashlib.sha256(data).hexdigest() != checksum:
        raise ValueError("Downloaded model checksum does not match")
    output.parent.mkdir(exist_ok=True, parents=True)
    with TemporaryDirectory(dir=output.parent) as directory:
        staged = Path(directory) / output.name
        staged.write_bytes(data)
        staged.replace(output)
    print(output)


if __name__ == "__main__":
    main()
