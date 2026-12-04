from guardrails import Guard
from guardrails.settings import settings as _guardrails_settings
from guardrails.validator_base import (
    Validator,
    register_validator,
    PassResult,
    FailResult,
)
from guardrails.errors import ValidationError


# ── Validator: Output minimum length ────────────────────────────
@register_validator(name="output-not-empty", data_type="string")
class OutputNotEmpty(Validator):
    def validate(self, value, metadata):
        if not value or len(value.strip()) < 20:
            return FailResult(
                error_message="LLM ka response bahut chota hai."
            )
        return PassResult()


_guard = Guard()
try:
    _guard.configure(allow_metrics_collection=False)
except Exception:  # older/newer guardrails-ai without configure(): the settings flags below still apply
    pass
_guardrails_settings.rc.enable_metrics = False
_guardrails_settings.disable_tracing = True

# Output guard — LLM ka response check karta hai
output_guard = _guard.use(OutputNotEmpty())
