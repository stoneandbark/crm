import frappe
from frappe import _
from frappe.model.document import Document


class CRMTelnyxSettings(Document):
	def validate(self):
		if not self.enabled:
			return
		required = ("api_key", "public_key", "credential_connection_id", "call_control_app_id")
		missing = [self.meta.get_label(f) for f in required if not self.get(f)]
		if missing:
			frappe.throw(_("Required to enable Telnyx: {0}").format(", ".join(missing)))
