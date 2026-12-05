"""Launch the loopback server with the local MySQL development fixtures."""

import argparse
import os

import uvicorn

from app.config import get_settings
from app.dev_setup import prepare


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()

    try:
        seed = prepare(with_token=False)
    except RuntimeError as exc:
        raise SystemExit(str(exc)) from None

    settings = get_settings()
    os.environ["DB_NAME"] = str(seed["database"])
    os.environ["NARAE_MALE_ROOM_ID"] = str(seed["roomId"])
    if all(value is None for value in (
        settings.campus_latitude, settings.campus_longitude, settings.campus_radius_m,
    )):
        # Approximate circular area for local Anseong campus testing.
        os.environ["CAMPUS_LATITUDE"] = "37.011667"
        os.environ["CAMPUS_LONGITUDE"] = "127.264072"
        os.environ["CAMPUS_RADIUS_M"] = "300"
    get_settings.cache_clear()

    uvicorn.run("app.main:app", host="127.0.0.1", port=args.port)


if __name__ == "__main__":
    main()
