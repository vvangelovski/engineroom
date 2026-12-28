from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ActorRef:
    """
    Someone or something that can be held to account: a user, a client of an API, a device.
    It's a name and not a proof. The project decides what each kind may do.
    """

    kind: str
    # Whose keys these are. The same key from another issuer is someone else.
    issuer: str
    key: str

    def __post_init__(self):
        for name in ["kind", "issuer", "key"]:
            value = getattr(self, name)
            if not isinstance(value, str):
                raise TypeError(f"The {name} of an actor has to be a string.")
            if not value:
                raise ValueError(f"The {name} of an actor can't be empty.")


@dataclass(frozen=True, slots=True)
class CallContext:
    """
    Who is calling, where, and for whom. Made for every call by trusted code, after it has
    found out who that is. Making one gives nobody any rights.
    """

    actor: ActorRef
    workspace: str
    # In the log, and in the traceback when an operation crashes.
    correlation_id: str
    # Both or neither. The project looks up whether the grant is real and still valid.
    on_behalf_of: ActorRef | None = None
    grant_id: str | None = None
    # Set by execute(), for the operation to pass on to the service.
    expected_revision: str | None = None

    def __post_init__(self):
        if not isinstance(self.actor, ActorRef):
            raise TypeError("The actor has to be an ActorRef.")
        if not isinstance(self.on_behalf_of, ActorRef | None):
            raise TypeError("on_behalf_of has to be an ActorRef.")
        if bool(self.on_behalf_of) != bool(self.grant_id):
            raise ValueError("on_behalf_of and grant_id go together.")
        if self.on_behalf_of == self.actor:
            raise ValueError("Someone acting for themselves needs no on_behalf_of.")

    @property
    def is_delegated(self):
        return self.on_behalf_of is not None
