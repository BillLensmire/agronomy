"""Background handlers. A failed AI run is not retried automatically (each attempt costs the farm money);
the page shows the error and a Try again button."""
import logging

from core.jobs import PermanentError, enqueue, handler

from . import services
from .claude import ClaudeError
from .models import ChatMessage, LabInterpretation, PhotoDiagnosis, Proposal, RunStatus

log = logging.getLogger("agronomist.jobs")

RUNNERS = {
    # kind: (model, status field, runner)
    "ai.chat": (ChatMessage, "status", services.run_chat),
    "ai.lab": (LabInterpretation, "status", services.run_lab),
    "ai.plan": (Proposal, "run_status", services.run_plan),
    "ai.photo": (PhotoDiagnosis, "status", services.run_photo),
}


def start(kind: str, obj) -> None:
    """Mark obj as waiting and queue its run."""
    _model, field, _ = RUNNERS[kind]
    setattr(obj, field, RunStatus.PENDING)
    obj.error = ""
    obj.save(update_fields=[field, "error"])
    enqueue(kind, pk=obj.pk)


def run_now(kind: str, pk: int) -> None:
    model, field, runner = RUNNERS[kind]
    obj = model.objects.filter(pk=pk).first()
    if obj is None:
        raise PermanentError(f"{model.__name__} {pk} no longer exists")
    model.objects.filter(pk=pk).update(**{field: RunStatus.RUNNING})
    try:
        runner(obj)
    except ClaudeError as exc:
        model.objects.filter(pk=pk).update(**{field: RunStatus.FAILED, "error": str(exc)})
        raise PermanentError(str(exc)) from exc
    except Exception as exc:
        log.exception("AI run %s %s failed", kind, pk)
        model.objects.filter(pk=pk).update(**{field: RunStatus.FAILED,
                                              "error": "Something went wrong on our side. Try again; if it keeps "
                                                       "failing, tell the site admin."})
        raise PermanentError(str(exc)) from exc


def _make(kind):
    @handler(kind)
    def _run(job):
        run_now(kind, job.payload["pk"])
    return _run


for _kind in RUNNERS:
    _make(_kind)
