# fmt: off
#@pyrolyze
# fmt: on
from grip_pyrolyze import use_grip
from pyrolyze.api import ComponentRef, pyrolyze, use_effect, use_memo, use_state

from .graph_panel import graph_form
from .machines import machines_form
from .process_inspector import inspector_form
from .process_list import process_form
from .surface import TaskMount


@pyrolyze
def TaskPanel(tab, form, signal):
    frame = use_grip(tab.keys.key(signal))
    # Local controls and incoming samples can change independently.
    action, invalidate = use_state(0)
    binding = use_memo(lambda: TaskMount(tab, invalidate), deps=(tab, invalidate))
    use_effect(
        lambda: binding.set_items(form(tab)),
        deps=(binding, form, frame, action),
    )
    panel: ComponentRef[[object]] = tab.desk.host.module.panel
    panel(binding)


@pyrolyze
def ProcessList(tab):
    TaskPanel(tab, process_form, "gadren.frame")


@pyrolyze
def ProcessInspector(tab):
    TaskPanel(tab, inspector_form, "gadren.frame")


@pyrolyze
def Machines(tab):
    TaskPanel(tab, machines_form, "gadren.machines")


@pyrolyze
def SystemGraph(tab):
    TaskPanel(tab, graph_form, "gadren.frame")
