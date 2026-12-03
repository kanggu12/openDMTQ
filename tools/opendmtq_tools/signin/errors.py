"""Why a sign-in through a provider, a look at one or a change of one stopped: one error with a name (why), the values its
words take, and never a secret. The names are the module's whole vocabulary: the pages, the API, the command line, the
players' site and the launcher show a name's words (strings_signin.py, the launcher's own), and the record of sign-ins
(SignInEvent) keeps the name.

Each name has an outcome, what a door answers for it:

    ok            signed in
    wrong         the login or the password is not right (a person not found, a wrong password: never told apart at a door)
    off           the person's account is switched off, locked or its password ran out, at the provider or here
    not_allowed   the provider says who it is, and this server's rules or accounts let them in nowhere
    down          the provider did not answer, or not as a provider does: nothing is said of the person
    refused       the sign-in itself was not right: run out, begun in another browser, a token that does not check
"""

# name: (outcome, the values its words take). The order is that of the steps a sign-in or a test goes through.
WHYS = {
    # -------- reaching it: both kinds
    "bad_address": ("down", ("address",)),          # no address this server can use
    "name_unknown": ("down", ("host",)),            # the name is not found
    "no_answer": ("down", ("address",)),            # nothing listens there
    "timeout": ("down", ("address", "seconds")),    # no answer in time
    "tls_authority": ("down", ("address",)),        # a certificate no authority this server trusts has signed
    "tls_name": ("down", ("host", "names")),        # a certificate of another name
    "tls_expired": ("down", ("address",)),          # a certificate past its end, or not begun
    "tls_none": ("down", ("address",)),             # no encryption there (plain HTTP, no StartTLS)
    "tls_failed": ("down", ("address", "detail")),  # the handshake stopped for another reason
    "client_cert_needed": ("down", ("address",)),   # it asks for a client certificate
    "client_cert_refused": ("down", ("address",)),  # it refused the one given
    "ca_unreadable": ("down", ("path",)),           # the authority's certificate cannot be read
    "client_cert_unreadable": ("down", ("path",)),  # the client certificate or its key cannot be read or do not fit
    # -------- this server's own side
    "no_library": ("down", ("library",)),           # the library the kind needs is not installed (an older host install)
    "secret_missing": ("down", ("secret",)),        # a secret the provider needs was never typed
    "secret_unreadable": ("down", ("secret",)),     # the key that opens it is not here, or it was typed for another address
    "database": ("down", ()),                       # this server's database could not take or give a row now
    # -------- an OpenID Connect provider
    "not_oidc": ("down", ("address", "detail")),    # no discovery document there
    "issuer_differs": ("down", ("given", "named")),  # the document names another issuer
    "issuer_shared": ("down", ("issuer",)),         # an issuer for every tenant: each person's token names another
    "no_code_flow": ("down", ()),                   # it offers no authorization code flow
    "no_keys": ("down", ("address",)),              # it publishes no key this server can check a token with
    "client_wrong": ("down", ("client",)),          # the client's ID or secret is not its
    "return_refused": ("refused", ("return_url",)),  # it does not know the return address
    "sign_out_refused": ("refused", ("return_url",)),  # it does not send a browser that signed out back to the address
    "return_https": ("refused", ("return_url",)),   # it takes https return addresses only
    "other_return": ("refused", ("return_url",)),   # the answer came to another service's return address
    "cancelled": ("refused", ()),                   # the person said no there, or closed it
    "provider_error": ("refused", ("error",)),      # it came back with an error of its own (its short code, nothing more)
    "code_refused": ("refused", ()),                # its code was used already or ran out
    "token_signature": ("refused", ()),             # the ID token is not signed by a key of its
    "token_issuer": ("refused", ("given", "named")),  # the ID token names another issuer
    "token_audience": ("refused", ("client",)),     # the ID token is for another client
    "token_time": ("refused", ("seconds",)),        # the two clocks are too far apart, or the token is old
    "token_nonce": ("refused", ()),                 # the ID token is of another sign-in
    "token_bad": ("refused", ("detail",)),          # no ID token, or one that does not read
    # -------- a directory
    "not_ldap": ("down", ("address",)),             # something else answers there
    "bind_wrong": ("down", ("account",)),           # the service account or its password is not right
    "bind_off": ("down", ("account",)),             # the service account is switched off, locked or out of date
    "bind_needed": ("down", ()),                    # it tells an unnamed reader nothing
    "base_unknown": ("down", ("base",)),            # there is no such place in the directory
    "base_empty": ("down", ("base",)),              # nobody is found there
    "filter_bad": ("down", ("filter",)),            # the directory does not read the filter
    "referred": ("down", ("address",)),             # it names another server for that place (never followed)
    "no_subject": ("down", ("attribute",)),         # the person's entry has no lasting id
    "several": ("wrong", ("login",)),               # the filter finds more than one person
    # -------- the person
    "nobody": ("wrong", ("login",)),                # no such person there
    "password_wrong": ("wrong", ("login",)),        # the password is not theirs
    "person_off": ("off", ("login",)),              # switched off at the provider
    "person_expired": ("off", ("login",)),          # past the day the provider keeps them until
    "person_locked": ("off", ("login",)),           # locked there after wrong passwords
    "person_tries": ("wrong", ("login", "minutes")),  # too many wrong passwords were typed for them here: the directory is not asked
    "person_stopped": ("wrong", ("login",)),        # one more wrong password could lock them there, and only a sign-in there sets it back
    "password_expired": ("off", ("login",)),        # the password ran out there, or must be changed first
    "rules_refuse": ("not_allowed", ("login",)),    # the rules let them in nowhere
    "groups_cut": ("refused", ("login", "group")),  # the provider did not give all their groups, and a rule names one
    "group_unknown": ("down", ("group",)),          # a rule's group is in the directory no more
    "group_twice": ("down", ("group", "places")),   # two groups have the name a rule gives without a place
    "no_account": ("not_allowed", ("login",)),      # the provider makes no accounts, and none here is linked to them
    "account_off": ("off", ("login",)),             # the account here is switched off
    "no_free_id": ("not_allowed", ("login",)),      # no ID could be made of their name here
    "owners_id": ("not_allowed", ("login", "account")),  # their account's ID is the owner's now
    "person_linked": ("not_allowed", ("login", "account")),  # an account's link: they sign in to another account already
    "account_linked": ("not_allowed", ("login", "account")),  # an account's link: the account has its person there already
    "not_admin": ("not_allowed", ("login",)),       # signed in at the admin pages' door without admin rights
    # -------- the sign-in under way
    "provider_gone": ("refused", ()),               # no such provider (removed meanwhile)
    "provider_off": ("refused", ()),                # switched off
    "door_closed": ("refused", ("door",)),          # it does not serve this door
    "ran_out": ("refused", ()),                     # more than ten minutes, used already, or begun in another browser
    "too_many": ("refused", ()),                    # an address began too many sign-ins in ten minutes
    "bad_request": ("refused", ("field",)),         # a parameter that is missing or is not one
    # -------- a change of a provider
    "links_asked": ("refused", ("linked",)),        # another service while accounts are linked to its people (LinksAsked)
}

# A door's word for each outcome: what a person at a sign-in form reads, where a why would say too much to a stranger.
OUTCOMES = ("ok", "wrong", "off", "not_allowed", "down", "refused")

# What a person at a door may read of why, beside the outcome's own words: their own sign-in's, never one of the
# provider's setup (that is the owner's, on the Sign-in page).
PERSONS = ("cancelled", "ran_out", "person_off", "person_expired", "person_locked", "person_tries", "person_stopped", "password_expired",
           "account_off", "no_account", "rules_refuse", "not_admin", "no_free_id", "owners_id", "person_linked", "account_linked", "provider_off",
           "provider_gone", "door_closed", "token_time", "too_many")


class SignInError(Exception):
    """A sign-in, a test or a change that stopped. why: a name of WHYS; values: what its words take. Never holds a
    password, a token, a code or a client's secret: it goes to logs, pages and the API as it is."""

    def __init__(self, why, **values):
        super().__init__(why)
        self.why = why
        self.values = values

    @property
    def outcome(self):
        """What a door answers for it (OUTCOMES)."""
        return WHYS.get(self.why, ("down", ()))[0]

    def __str__(self):
        # For a log: the name and its values, which hold no secret.
        return self.why + (f" ({', '.join(f'{k}: {v}' for k, v in sorted(self.values.items()))})" if self.values else "")


class LinksAsked(SignInError):
    """A change that makes a provider another one (another issuer, another directory) while accounts are linked to its people:
    it is kept once fields["links"] says whether they are the same people ("keep": the service has a new address) or others
    ("drop": the links go, the accounts stay). linked: how many accounts."""

    def __init__(self, linked):
        super().__init__("links_asked", linked=linked)
        self.linked = linked


class BadFields(SignInError):
    """A provider's fields that cannot be kept as they are. fields: {the field's name: why}, every one at once, so that a
    form marks them all ("name": "missing", "settings.issuer": "not_https", "rules.rules.1.role": "unknown"); the names of
    why are providers.FIELD_WHYS. choices: what a field may be instead, where there is a list of it ("rules.rules.0.group": the
    places of the groups of that name)."""

    def __init__(self, fields, choices=None):
        super().__init__("bad_fields")
        self.fields = dict(fields)
        self.choices = dict(choices or {})

    def __str__(self):
        return "bad_fields (" + ", ".join(f"{k}: {v}" for k, v in sorted(self.fields.items())) + ")"
