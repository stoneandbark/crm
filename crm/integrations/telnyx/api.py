import json
from datetime import datetime
from zoneinfo import ZoneInfo

import frappe
import requests
from frappe import _
from frappe.utils import get_datetime, get_system_timezone, time_diff_in_seconds

from crm.integrations.api import find_contact_by_phone_number

from .handler import (
	encode_state,
	find_attender,
	get_client,
	get_credential,
	get_settings,
	phone_number,
	read_agent,
	sign_agent,
	sip_address,
	verify_webhook,
	webhook_url,
)

FINAL_STATUSES = ("Completed", "Failed", "Busy", "No Answer", "Canceled")


@frappe.whitelist()
def generate_access_token():
	"""Login token for the browser SDK, for the current user only."""
	user = frappe.session.user
	if not frappe.has_permission("CRM Call Log", "create"):
		frappe.throw(_("Not permitted"), frappe.PermissionError)

	from_number = frappe.db.get_value("CRM Telephony Agent", user, "telnyx_number")
	if not from_number:
		return {"ok": False, "error": _("No Telnyx number is assigned to you")}

	credential_id, _sip_username = get_credential(user)
	return {
		"ok": True,
		"token": get_client().telephony_credentials.create_token(credential_id),
		"from_number": from_number,
		"client_state": sign_agent(user),
	}


# Telnyx calls this without a session. The signature check is the authentication.
@frappe.whitelist(allow_guest=True, methods=["POST"])  # nosemgrep: guest-whitelisted-method
def webhook():
	raw = frappe.request.get_data(as_text=True)
	verify_webhook(raw, frappe.request.headers)

	data = json.loads(raw)["data"]
	handler = {
		"call.initiated": on_initiated,
		"call.bridged": on_bridged,
		"call.hangup": on_hangup,
		"call.recording.saved": on_recording_saved,
	}.get(data["event_type"])

	if handler:
		handler(data["payload"], data.get("occurred_at"))


def on_initiated(payload: dict, occurred_at: str | None):
	settings = get_settings()
	connection = payload.get("connection_id")

	# a call placed from the browser is held ("parked") until we route it
	if connection == settings.credential_connection_id and payload.get("state") == "parked":
		route_outgoing(payload, settings)
	# the leg we create when routing has direction "outgoing", so it is skipped here
	elif connection == settings.call_control_app_id and payload.get("direction") == "incoming":
		route_incoming(payload, settings)


def route_outgoing(payload: dict, settings):
	client = get_client(settings)
	call_control_id = payload["call_control_id"]
	user = read_agent(payload.get("client_state"))
	from_number = user and frappe.db.get_value("CRM Telephony Agent", user, "telnyx_number")
	to_number = phone_number(payload.get("to"))

	if not from_number or not to_number.startswith("+"):
		client.calls.actions.hangup(call_control_id)
		return

	create_call_log(
		payload["call_session_id"],
		type="Outgoing",
		caller=user,
		to=to_number,
		**{"from": from_number},
	)
	transfer(client, call_control_id, to=to_number, from_=from_number, settings=settings)


def route_incoming(payload: dict, settings):
	client = get_client(settings)
	call_control_id = payload["call_control_id"]
	from_number = phone_number(payload.get("from"))
	to_number = phone_number(payload.get("to"))
	agent = find_attender(to_number, from_number)

	create_call_log(
		payload["call_session_id"],
		type="Incoming",
		receiver=agent.name if agent else None,
		to=to_number,
		**{"from": from_number},
	)

	if not agent:
		client.calls.actions.reject(call_control_id, cause="USER_BUSY")
		return

	if agent.call_receiving_device == "Phone":
		destination = agent.mobile_no
	else:
		destination = sip_address(agent.telnyx_sip_username)
	transfer(client, call_control_id, to=destination, from_=from_number, settings=settings)


def transfer(client, call_control_id: str, *, to: str, from_: str, settings):
	options = {}
	if settings.record_calls:
		options = {"record": "record-from-answer", "record_format": "mp3"}

	client.calls.actions.transfer(
		call_control_id,
		to=to,
		from_=from_,
		timeout_secs=30,
		# Telnyx ignores a repeat, so a redelivered webhook does not dial twice
		command_id=f"crm-transfer-{call_control_id}"[:255],
		client_state=encode_state({"leg": "caller"}),
		target_leg_client_state=encode_state({"leg": "callee"}),
		webhook_url=webhook_url(),
		**options,
	)


def create_call_log(call_id: str, **fields):
	if frappe.db.exists("CRM Call Log", call_id):
		return

	call_log = frappe.get_doc(
		{
			"doctype": "CRM Call Log",
			"id": call_id,
			"status": "Ringing",
			"telephony_medium": "Telnyx",
			**fields,
		}
	)
	link_contact(fields["to"] if fields["type"] == "Outgoing" else fields["from"], call_log)
	call_log.insert(ignore_permissions=True, ignore_if_duplicate=True)
	frappe.db.commit()  # later webhooks for this call must find the log  # nosemgrep


def link_contact(number: str, call_log):
	contact = find_contact_by_phone_number(number)
	if not contact.get("name"):
		return
	if contact.get("lead"):
		call_log.link_with_reference_doc("CRM Lead", contact["lead"])
	elif contact.get("deal"):
		call_log.link_with_reference_doc("CRM Deal", contact["deal"])
	else:
		call_log.link_with_reference_doc("Contact", contact["name"])


def on_bridged(payload: dict, occurred_at: str | None):
	call_log = get_call_log(payload)
	if not call_log or call_log.status in FINAL_STATUSES or call_log.status == "In Progress":
		return
	call_log.status = "In Progress"
	call_log.start_time = to_system_time(occurred_at)
	call_log.save(ignore_permissions=True)


def on_hangup(payload: dict, occurred_at: str | None):
	call_log = get_call_log(payload)
	# both legs report a hangup; the first one decides
	if not call_log or call_log.status in FINAL_STATUSES:
		return

	call_log.end_time = to_system_time(occurred_at)
	if call_log.status == "In Progress":
		call_log.status = "Completed"
		call_log.duration = time_diff_in_seconds(call_log.end_time, get_datetime(call_log.start_time))
	else:
		call_log.status = {
			"user_busy": "Busy",
			"timeout": "No Answer",
			"originator_cancel": "Canceled",
			"normal_clearing": "No Answer",
		}.get(payload.get("hangup_cause"), "Failed")
	call_log.save(ignore_permissions=True)


def on_recording_saved(payload: dict, occurred_at: str | None):
	url = (payload.get("recording_urls") or {}).get("mp3")
	if url and get_call_log(payload):
		# Telnyx download links expire within minutes, so keep our own copy
		frappe.enqueue(
			"crm.integrations.telnyx.api.save_recording",
			queue="short",
			call_id=payload["call_session_id"],
			url=url,
		)


def save_recording(call_id: str, url: str):
	response = requests.get(url, timeout=60)
	response.raise_for_status()
	# the job runs as Guest, the user of the webhook request
	file = frappe.get_doc(
		{
			"doctype": "File",
			"file_name": f"telnyx-{call_id}.mp3",
			"attached_to_doctype": "CRM Call Log",
			"attached_to_name": call_id,
			"is_private": 1,
			"content": response.content,
		}
	).insert(ignore_permissions=True)
	frappe.db.set_value("CRM Call Log", call_id, "recording_url", file.file_url)


def get_call_log(payload: dict):
	call_id = payload.get("call_session_id")
	if call_id and frappe.db.exists("CRM Call Log", call_id):
		# lock: the two legs' webhooks can arrive at the same moment
		return frappe.get_doc("CRM Call Log", call_id, for_update=True)
	return None


def to_system_time(timestamp: str | None) -> str:
	moment = datetime.fromisoformat((timestamp or "").replace("Z", "+00:00")) if timestamp else None
	moment = moment or datetime.now(ZoneInfo("UTC"))
	return moment.astimezone(ZoneInfo(get_system_timezone())).strftime("%Y-%m-%d %H:%M:%S")
