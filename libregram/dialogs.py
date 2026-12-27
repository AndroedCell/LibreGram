from rich.text import Text
from textual.app import ComposeResult
from textual.containers import Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, Input, OptionList, Static

from .security import clean


class Dialog(ModalScreen):
    BINDINGS = (("escape", "cancel", "Назад"),)

    def __init__(
        self,
        title: str,
        items: list[str] | None = None,
        *,
        value: str | None = None,
        secret: bool = False,
        body: str | Text = "",
        qr: bool = False,
    ):
        super().__init__()
        self.heading = title
        self.items = items
        self.initial = value
        self.secret = secret
        self.body = body
        self.qr = qr

    def compose(self) -> ComposeResult:
        with Vertical(id="box"):
            yield Static(Text(clean(self.heading)), id="heading")
            if self.body:
                with VerticalScroll(id="details"):
                    yield Static(
                        self.body
                        if isinstance(self.body, Text)
                        else Text(clean(self.body)),
                        classes="qr" if self.qr else "",
                    )
            if self.initial is not None:
                yield Input(
                    value=self.initial, password=self.secret, select_on_focus=False
                )
            if self.items:
                yield OptionList(*(Text(clean(x)) for x in self.items))
            yield Button("Назад   Esc", compact=True)

    def on_mount(self) -> None:
        if self.initial is not None:
            self.query_one(Input).focus()
        elif self.items:
            self.query_one(OptionList).focus()
        elif self.body:
            self.query_one(VerticalScroll).focus()

    def on_button_pressed(self) -> None:
        self.action_cancel()

    def action_cancel(self) -> None:
        self.dismiss(None)

    def on_input_submitted(self, event: Input.Submitted) -> None:
        self.dismiss(event.value)

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        event.stop()
        self.dismiss(event.option_index)
