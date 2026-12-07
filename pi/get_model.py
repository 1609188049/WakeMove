"""Download a verified copy of Google's MoveNet Lightning INT8 model."""
import argparse
import hashlib
from io import BytesIO
from pathlib import Path
import tarfile
from tempfile import TemporaryDirectory
from urllib.request import urlopen

URL = "https://www.kaggle.com/api/v1/models/google/movenet/tfLite/singlepose-lightning-tflite-int8/1/download"
SHA256 = "cd7cc22fa946e5d146a7b98d496853e1923e22828d3972d579973f27f91bb105"
DEFAULT_MODEL = Path.home() / ".local/share/wakemove/movenet-lightning.tflite"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=DEFAULT_MODEL)
    args = parser.parse_args()
    with urlopen(URL, timeout=30) as response:
        data = response.read(4_000_000)
    with tarfile.open(fileobj=BytesIO(data), mode="r:gz") as archive:
        member = archive.getmember("4.tflite")
        if not member.isfile() or member.size > 3_000_000:
            raise ValueError("Unexpected model member")
        with archive.extractfile(member) as stream:
            model = stream.read()
    if hashlib.sha256(model).hexdigest() != SHA256:
        raise ValueError("Downloaded model checksum does not match")
    args.output.parent.mkdir(exist_ok=True, parents=True)
    with TemporaryDirectory(dir=args.output.parent) as directory:
        staged = Path(directory) / args.output.name
        staged.write_bytes(model)
        staged.replace(args.output)
    print(args.output)


if __name__ == "__main__":
    main()
