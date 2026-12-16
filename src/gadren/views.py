# fmt: off
#@pyrolyze
# fmt: on
from pyrolyze.api import ComponentRef, pyrolyze, use_memo

from .machines import machines_form
from .panels import graph_form, inspector_form, process_form
from .surface import TaskMount


@pyrolyze
def TaskPanel(tab, form):
    binding = use_memo(
        lambda: TaskMount(tab.desk.host, "page", tab, form), deps=(tab, form)
    )
    panel: ComponentRef[[object]] = tab.desk.host.module.panel
    panel(binding)


@pyrolyze
def ProcessList(tab):
    TaskPanel(tab, process_form)


@pyrolyze
def ProcessInspector(tab):
    TaskPanel(tab, inspector_form)


@pyrolyze
def Machines(tab):
    TaskPanel(tab, machines_form)


@pyrolyze
def SystemGraph(tab):
    TaskPanel(tab, graph_form)
