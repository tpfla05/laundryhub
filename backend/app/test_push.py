"""Inspect or explicitly send a test push to one existing MySQL subscription."""

import argparse

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from app.database import get_engine
from app.notifications import push_configured
from app.schema import subscription
from app.worker import send_push


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--subscription-id", type=int, required=True)
    parser.add_argument("--send", action="store_true", help="Send one real test push (default: inspect only)")
    args = parser.parse_args(argv)
    if args.subscription_id <= 0:
        parser.error("--subscription-id must be positive")
    if not push_configured():
        raise SystemExit("Configure VAPID_PUBLIC_KEY, VAPID_PRIVATE_KEY and VAPID_SUBJECT in backend/.env.")
    try:
        with get_engine().connect() as connection:
            sub = connection.execute(select(subscription).where(
                subscription.c.subscription_id == args.subscription_id)).mappings().one_or_none()
    except (RuntimeError, SQLAlchemyError):
        raise SystemExit("Database unavailable. Check MySQL and backend/.env.") from None
    if sub is None:
        raise SystemExit("Subscription not found. Register the browser subscription first.")
    if not args.send:
        print(f"Subscription {args.subscription_id} is registered. No push sent; add --send to send one test push.")
        return
    payload = {"title": "LaundryHub · 푸시 테스트", "body": "테스트 알림입니다. 실제 세탁 종료 알림이 아닙니다.",
        "tag": f"laundryhub-test-{args.subscription_id}"}
    try:
        send_push(sub, payload)
    except Exception as exc:
        code = getattr(getattr(exc, "response", None), "status_code", None)
        reason = f"HTTP {code}" if code is not None else type(exc).__name__
        raise SystemExit(f"Push failed: {reason}") from None
    print("Push accepted by the push service. Check notification receipt on the target browser.")


if __name__ == "__main__":
    main()
