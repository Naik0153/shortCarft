import os
from typing import Any, Dict, Optional

import stripe

from db_service import grant_credits
from plans import PLANS, TOPUP_PACKS


def is_stripe_configured() -> bool:
    return bool(os.getenv("STRIPE_SECRET_KEY", "").strip())


def _configure_stripe() -> None:
    stripe.api_key = os.getenv("STRIPE_SECRET_KEY", "").strip()


async def create_checkout_session(
    user: Dict[str, Any], target_id: str
) -> Dict[str, Any]:
    """Create a Stripe Checkout session for Pro/Team subscription or Top-Up pack."""
    base_url = os.getenv("APP_BASE_URL", "http://127.0.0.1:8000").strip().rstrip("/")
    is_plan = target_id in ("pro", "team")
    is_topup = target_id in TOPUP_PACKS

    if not is_plan and not is_topup:
        raise ValueError("Invalid plan or top-up pack selected.")

    if is_topup and not PLANS.get(user["plan_id"], PLANS["free"])["can_topup"]:
        raise ValueError("Credit top-up packs are available on Pro and Team plans. Upgrade to Pro first!")

    if not is_stripe_configured():
        return {
            "stripe_configured": False,
            "checkout_url": None,
            "message": "Stripe is in local sandbox mode (STRIPE_SECRET_KEY not set in .env).",
        }

    _configure_stripe()
    price_map = {
        "pro": os.getenv("STRIPE_PRICE_PRO", "").strip(),
        "team": os.getenv("STRIPE_PRICE_TEAM", "").strip(),
        "topup_250": os.getenv("STRIPE_PRICE_TOPUP_250", "").strip(),
        "topup_1000": os.getenv("STRIPE_PRICE_TOPUP_1000", "").strip(),
    }
    price_id = price_map.get(target_id)

    line_item: Dict[str, Any]
    if price_id:
        line_item = {"price": price_id, "quantity": 1}
    elif is_plan:
        plan = PLANS[target_id]
        line_item = {
            "price_data": {
                "currency": "usd",
                "product_data": {"name": f"ShortCraft {plan['name']} ({plan['monthly_credits']} credits/mo)"},
                "unit_amount": int(plan["price_usd"] * 100),
                "recurring": {"interval": "month"},
            },
            "quantity": 1,
        }
    else:
        pack = TOPUP_PACKS[target_id]
        line_item = {
            "price_data": {
                "currency": "usd",
                "product_data": {"name": f"ShortCraft {pack['name']}"},
                "unit_amount": int(pack["price_usd"] * 100),
            },
            "quantity": 1,
        }

    kwargs: Dict[str, Any] = {
        "mode": "subscription" if is_plan else "payment",
        "line_items": [line_item],
        "success_url": f"{base_url}/?checkout=success&target={target_id}",
        "cancel_url": f"{base_url}/?checkout=canceled",
        "client_reference_id": user["id"],
        "metadata": {"user_id": user["id"], "target_id": target_id},
    }
    if user.get("stripe_customer_id"):
        kwargs["customer"] = user["stripe_customer_id"]
    else:
        kwargs["customer_email"] = user["email"]

    session = stripe.checkout.Session.create(**kwargs)
    return {"stripe_configured": True, "checkout_url": session.url}


async def create_portal_session(user: Dict[str, Any]) -> Dict[str, Any]:
    if not is_stripe_configured() or not user.get("stripe_customer_id"):
        return {
            "stripe_configured": is_stripe_configured(),
            "portal_url": None,
            "message": "No active Stripe customer record found yet.",
        }
    _configure_stripe()
    base_url = os.getenv("APP_BASE_URL", "http://127.0.0.1:8000").strip().rstrip("/")
    session = stripe.billing_portal.Session.create(
        customer=user["stripe_customer_id"],
        return_url=f"{base_url}/",
    )
    return {"stripe_configured": True, "portal_url": session.url}


async def handle_stripe_webhook(payload: bytes, sig_header: Optional[str]) -> Dict[str, Any]:
    _configure_stripe()
    wh_secret = os.getenv("STRIPE_WEBHOOK_SECRET", "").strip()
    if wh_secret and sig_header:
        event = stripe.Webhook.construct_event(payload, sig_header, wh_secret)
    else:
        event = stripe.Event.construct_from(stripe.util.json.loads(payload.decode("utf-8")), stripe.api_key)

    etype = event["type"]
    obj = event["data"]["object"]

    if etype == "checkout.session.completed":
        meta = obj.get("metadata") or {}
        user_id = meta.get("user_id") or obj.get("client_reference_id")
        target_id = meta.get("target_id")
        cust_id = obj.get("customer")
        sub_id = obj.get("subscription")
        if user_id and target_id in ("pro", "team"):
            plan = PLANS[target_id]
            await grant_credits(
                user_id=user_id,
                amount=plan["monthly_credits"],
                action="stripe_upgrade",
                description=f"Upgraded to {plan['name']} ({plan['monthly_credits']} credits)",
                new_plan_id=target_id,
                stripe_customer_id=cust_id,
                stripe_subscription_id=sub_id,
                reset_usage=True,
            )
        elif user_id and target_id in TOPUP_PACKS:
            pack = TOPUP_PACKS[target_id]
            await grant_credits(
                user_id=user_id,
                amount=pack["credits"],
                action="credit_topup",
                description=f"Purchased {pack['name']} (+{pack['credits']} credits)",
                stripe_customer_id=cust_id,
            )
    elif etype == "invoice.paid":
        meta = (obj.get("subscription_details") or {}).get("metadata") or {}
        user_id = meta.get("user_id")
        target_id = meta.get("target_id")
        if user_id and target_id in ("pro", "team"):
            plan = PLANS[target_id]
            await grant_credits(
                user_id=user_id,
                amount=plan["monthly_credits"],
                action="monthly_reset",
                description=f"Stripe invoice paid: {plan['name']} renewal (+{plan['monthly_credits']} credits)",
                new_plan_id=target_id,
                reset_usage=True,
            )
    elif etype == "customer.subscription.deleted":
        meta = obj.get("metadata") or {}
        user_id = meta.get("user_id")
        if user_id:
            await grant_credits(
                user_id=user_id,
                amount=0,
                action="subscription_canceled",
                description="Subscription ended — reverted to Free plan",
                new_plan_id="free",
            )

    return {"received": True, "type": etype}
