"""The generic client for someone at a terminal. It shows labels, and never a key."""

from .client import NoAnswer, Refused, Unsupported, read_answer

REFUSALS = {
    "invalid": "This wasn't saved:",
    "stale": "It has changed since you opened it, so nothing was saved.",
    "command_reused": "The server took this for another message, and saved nothing new.",
    "unavailable": "This isn't available to you any more.",
    "forbidden": "You can't do this now.",
    "invalid_page": "There's no such page.",
}
LIMITS = {
    "min_length": "at least {} characters",
    "max_length": "at most {} characters",
    "min_value": "at least {}",
    "max_value": "at most {}",
}
HOW = {"integer": "a whole number", "boolean": "y or n", "date": "such as 2026-12-31"}


class Closed(Exception):
    """They're done, or nobody is there any more."""


class Back(Exception):
    pass


class Terminal:
    def __init__(self, client, input, output):
        self.client, self.input, self.output = client, input, output
        self.said = ""

    def run(self):
        try:
            self._resources()
        except Closed:
            self._say("")

    # Screens

    def _resources(self):
        while True:
            found = self._load(self.client.resources)
            if found is not None:
                self._title("What you can find here")
                if not found:
                    self._say("There's nothing here for you.")
                self._number([resource["label"] for resource in found])
            picked = self._pick(found or [], {"r": "refresh"})
            if picked != "r":
                self._records(picked["key"])

    def _records(self, resource):
        page = 1
        while True:
            found = self._load(self.client.records, resource, page)
            if found is None:
                # The last page can be gone, and the first one never is.
                if page == 1:
                    return
                page = 1
                continue
            self._title(
                f"{found['resource']['label']}, page {found['page']} of {found['pages']}"
            )
            if not found["records"]:
                self._say("Nothing here now.")
            self._number([self._line(found, record) for record in found["records"]])
            letters = {"r": "refresh", "b": "back"}
            if page < found["pages"]:
                letters["n"] = "next page"
            if page > 1:
                letters["p"] = "previous page"
            match self._pick(found["records"], letters):
                case "b":
                    return
                case "r":
                    pass
                case "n":
                    page += 1
                case "p":
                    page -= 1
                case record:
                    self._record(resource, record["id"], found["fields"])

    def _line(self, found, record):
        values = [show(record["values"][f["key"]]) for f in found["fields"]]
        offered = ", ".join(operation["label"] for operation in record["operations"])
        return " | ".join([*values, *([f"({offered})"] if offered else [])])

    def _record(self, resource, id, fields):
        while True:
            record = self._load(self.client.record, resource, id)
            if record is None:
                return
            self._values(record, fields)
            if not record["operations"]:
                self._say("There's nothing to do here now.")
            self._number([operation["label"] for operation in record["operations"]])
            picked = self._pick(record["operations"], {"r": "refresh", "b": "back"})
            if picked == "b":
                return
            if picked != "r":
                self._operation(resource, record, picked, fields)

    def _values(self, record, fields):
        self._say("")
        for each in fields:
            self._say(f"{each['label']}: {show(record['values'][each['key']])}")

    def _operation(self, resource, record, operation, fields):
        try:
            draft = self._start(self.client.start, resource, record, operation)
            while draft:
                self._fill(draft)
                if not self._confirm("Send it?"):
                    return
                draft = self._submit(draft, fields)
        except Back:
            return

    def _start(self, start, *args):
        """A draft, or ``None`` after saying why there's none."""
        try:
            draft = start(*args)
        except Unsupported as problem:
            self._say("This client can't ask for something that's required:")
            for input in problem.inputs:
                self._say(f"  {input['label']} ({input['type']})")
            self._say("Nothing was sent. It takes another client, or a newer one.")
            return None
        if draft is None:
            self._say("This can't be done here any more.")
            return None
        self._title(draft.operation["label"])
        self._say(
            "Enter keeps what's in brackets, /clear takes it out, /cancel goes back."
        )
        for input in draft.left_out:
            self._say(f"{input['label']} can't be asked here, and is left out.")
        return draft

    def _refresh(self, draft, fields):
        new = self.client.refresh(draft)
        if new:
            self._values(new.record, fields)
            self._say("Nothing was sent again. Look at your answers first.")
        return new

    def _submit(self, draft, fields):
        """The draft to go on with, or ``None`` when this is over."""
        unsure = False
        while True:
            try:
                lines = self.client.submit(draft)
            except NoAnswer as problem:
                unsure = True
                self._say(f"{problem} It may have been saved, or not.")
                if not self._confirm("Send the very same again?", yes="s", no="b"):
                    return None
                continue
            except Refused as refused:
                return self._refused(draft, refused, fields, unsure)
            self._say("Saved.")
            for line in lines:
                self._say(f"  {line['label']}: {show(line['value'])}")
            return None

    def _refused(self, draft, refused, fields, unsure):
        if refused.code == "unsupported_version":
            version = draft.operation["version"]
            self._say(f"The server doesn't take version {version} of this.")
        elif refused.code == "stale" and unsure:
            self._say(
                "It has changed since you opened it. That can be what you sent before."
            )
        else:
            self._say(explain(refused.code))
        match refused.code:
            case "invalid":
                inputs = draft.operation["inputs"]
                labels = {input["key"]: input["label"] for input in inputs}
                for key, errors in draft.errors.items():
                    label = "" if key == "__all__" else f"{labels.get(key, key)}: "
                    for error in errors:
                        self._say(f"  {label}{error['message']}")
                return draft
            case "command_reused":
                return draft
            case "stale" | "unsupported_version":
                if not self._confirm("Refresh it?"):
                    return None
                try:
                    return self._start(self._refresh, draft, fields)
                except (NoAnswer, Refused) as problem:
                    self._explain(problem)
                    return None
        # Without access they don't get their answers back either.
        return None

    # The form

    def _fill(self, draft):
        for input in draft.inputs:
            key = input["key"]
            hints = ["required"] if input["required"] else []
            hints += [t.format(input[n]) for n, t in LIMITS.items() if n in input]
            hints += [HOW[input["type"]]] if input["type"] in HOW else []
            label = input["label"] + (f" ({', '.join(hints)})" if hints else "")
            if input["type"] == "choice":
                self._say(label)
                self._number([choice["label"] for choice in input["choices"]])
                label = "Number"
            while True:
                now = show_answer(input, draft.answers[key])
                text = self._read(f"{label}{f' [{now}]' if now else ''}: ")
                if text == "/cancel":
                    raise Back
                if text == "":
                    break
                try:
                    draft.answers[key] = read_answer(
                        input, "" if text == "/clear" else text
                    )
                    break
                except ValueError as problem:
                    self._say(problem)

    # Talking

    def _load(self, call, *args):
        """What the server says, or ``None`` after telling them why not."""
        try:
            return call(*args)
        except (NoAnswer, Refused) as problem:
            self._explain(problem)
            return None

    def _explain(self, problem):
        text = explain(problem.code) if isinstance(problem, Refused) else str(problem)
        # On the way back, every screen would hear the same.
        if text != self.said:
            self._say(text)

    def _pick(self, options, letters):
        letters = {**letters, "q": "quit"}
        keys = ", ".join(f"{letter} {what}" for letter, what in letters.items())
        while True:
            text = self._read(f"{'Number, ' if options else ''}{keys}: ").strip()
            if text == "q":
                raise Closed
            if text in letters:
                return text
            places = {str(n): option for n, option in enumerate(options, 1)}
            if text in places:
                return places[text]
            self._say("Choose one of the numbers." if options else "Choose a letter.")

    def _confirm(self, question, *, yes="y", no="n"):
        while True:
            text = self._read(f"{question} ({yes}/{no}) ").strip().lower()
            if text in (yes, no):
                return text == yes

    def _read(self, prompt):
        self.output.write(plain(prompt))
        self.output.flush()
        self.said = ""
        line = self.input.readline()
        if not line:
            raise Closed
        return line.rstrip("\r\n")

    def _say(self, text):
        self.said = str(text)
        self.output.write(f"{plain(text)}\n")

    def _title(self, text):
        self._say("")
        self._say(text)

    def _number(self, labels):
        for number, label in enumerate(labels, 1):
            self._say(f"  {number}  {label}")


def explain(code):
    return REFUSALS.get(code, f"The server refused this: {code}.")


def show(value):
    if value is None or value == "":
        return "-"
    if isinstance(value, bool):
        return "yes" if value else "no"
    return str(value)


def show_answer(input, value):
    if value is None or value == "":
        return ""
    for choice in input.get("choices", []):
        if choice["value"] == value:
            return choice["label"]
    return show(value)


def plain(text):
    """One line. What comes from a server could move the cursor, or look like another line."""
    return "".join(c if c.isprintable() else "?" for c in str(text))
