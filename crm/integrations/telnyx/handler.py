import base64
import hashlib
import hmac
import json

import frappe
from frappe import _
from frappe.utils.password import get_encryption_key
from telnyx import Telnyx

from crm.utils.site_url import get_site_url

from ..twilio.twilio_handler import get_the_call_attender

WEBHOOK_PATH = "/api/method/crm.integrations.telnyx.api.webhook"


def get_settings():
	settings = frappe.get_cached_doc("CRM Telnyx Settings")
	if not settings.enabled:
		frappe.throw(_("Telnyx integration is not enabled"))
	return settings


def get_client(settings=None) -> Telnyx:
	settings = settings or get_settings()
	return Telnyx(api_key=settings.get_password("api_key"), timeout=10)


def verify_webhook(payload: str, headers) -> None:
	"""Raise unless the raw body carries a valid, recent Telnyx ED25519 signature."""
	settings = get_settings()
	try:
		Telnyx(api_key="unused").webhooks.unwrap(payload, headers=dict(headers), key=settings.public_key)
	except ValueError:
		frappe.throw(_("Invalid Telnyx webhook signature"), frappe.PermissionError)


def webhook_url() -> str:
	return get_site_url(WEBHOOK_PATH)


def _signature(user: str) -> str:
	return hmac.new(get_encryption_key().encode(), f"telnyx:{user}".encode(), hashlib.sha256).hexdigest()


def sign_agent(user: str) -> str:
	"""client_state for the browser to send back, so a webhook can tell which user is calling."""
	return encode_state({"user": user, "sig": _signature(user)})


def read_agent(client_state: str | None) -> str | None:
	try:
		state = json.loads(base64.b64decode(client_state or ""))
		user = state["user"]
		if hmac.compare_digest(state["sig"], _signature(user)):
			return user
	except (ValueError, KeyError, TypeError):
		pass
	return None


def encode_state(data: dict) -> str:
	return base64.b64encode(json.dumps(data).encode()).decode()


def phone_number(value: str | None) -> str:
	"""`sip:+14035550100@host` -> `+14035550100`."""
	return (value or "").removeprefix("sip:").split("@")[0]


def sip_address(sip_username: str) -> str:
	return f"sip:{sip_username}@sip.telnyx.com"


def get_credential(user: str) -> tuple[str, str]:
	"""The user's own telephony credential (id, sip_username), created on first use."""
	credential_id, sip_username = frappe.db.get_value(
		"CRM Telephony Agent", user, ["telnyx_credential_id", "telnyx_sip_username"]
	)
	if credential_id and sip_username:
		return credential_id, sip_username

	settings = get_settings()
	credential = (
		get_client(settings)
		.telephony_credentials.create(connection_id=settings.credential_connection_id, name=user)
		.data
	)
	frappe.db.set_value(
		"CRM Telephony Agent",
		user,
		{"telnyx_credential_id": credential.id, "telnyx_sip_username": credential.sip_username},
	)
	return credential.id, credential.sip_username


def find_attender(to_number: str, from_number: str) -> dict | None:
	"""The agent who should take a call to `to_number`."""
	agents = frappe.get_all(
		"CRM Telephony Agent",
		filters={"telnyx_number": to_number},
		fields=["name", "call_receiving_device", "mobile_no", "telnyx_sip_username"],
	)
	# a computer can only ring once it has signed in and been given a credential
	owners = {a.name: a for a in agents if a.call_receiving_device == "Phone" or a.telnyx_sip_username}
	return get_the_call_attender(owners, from_number)
