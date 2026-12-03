# Sign-in services

For the server's owner: people can sign in to the server with an account they have already, at Keycloak, Microsoft Entra
ID, Google, Authentik, AD FS, Okta or any other OpenID Connect service, or in Active Directory, OpenLDAP, FreeIPA, 389
Directory Server or any other LDAP directory. A server has none until its owner adds one. The accounts made on the
Accounts page and the owner's own ID and password sign in beside them all the time, also while a service does not
answer.

<p align="center">
  <img src="images/signin-page.jpg" alt="The Sign-in page of the admin pages: a tile for this server's own accounts, always on, and one for each sign-in service, Keycloak, Active Directory and Google in use, each with where it signs people in and its last sign-in, and a row that adds another" width="100%">
</p>

| A service with a page of its own (OpenID Connect) | A directory (LDAP) |
| :--- | :--- |
| Keycloak, Microsoft Entra ID, Google, Authentik, AD FS, Okta, any other OpenID Connect service | Active Directory, OpenLDAP, FreeIPA, 389 Directory Server, any other LDAP directory |
| The sign-in pages have a button, **Sign in with** its name. The person signs in on the service's own page and comes back signed in | The person types the ID and password they have there into the server's own form |
| The server never sees the password | The server asks the directory with it, over an encrypted connection, and does not keep it |

Each service signs people in where its owner chooses: the players' site, the PC client, the admin pages.

## Adding one

**Sign-in** in the menu of the [admin pages](admin.md), then **Add a sign-in service**. A step asks one thing:

<p align="center">
  <img src="images/signin-steps.jpg" alt="Six steps of adding Keycloak, each in the sheet at the window's right edge: the services to choose from; its address and realm with the redirect address to register there; the client's ID and secret; the check, every line of it passed; who can sign in and where; the name on the button, ready to turn on" width="100%">
</p>

| Step | What it asks |
| :--- | :--- |
| **Service** | Which one |
| **Address** | Where it is. For a service with a page of its own the step shows the **Redirect address** to register there, with **Copy** |
| **Client** or **Service account** | The client's ID and secret from the service, or the account the directory is read with. What else there is to set (scopes, claims, filters, attributes) is under **More settings**, filled in for the service chosen |
| **Check** | Nothing: the server goes through what a sign-in will need, line by line, and says in words where it stops. A service whose certificate an authority of your own signed stops there the first time, and the step of its certificates comes next |
| **People** | Who can sign in, where, and which group gets admin rights |
| **Turn on** | The name on the sign-in pages |

A new service with a page of its own then has **Try signing in** on its tile: one sign-in of your own in a new window,
which signs nobody in here and says which ID, groups and rights it came to. A directory's check looks one person up by
their ID, without a password.

### The redirect address

It is where a service sends a person back to:

```
https://play.example.com:8791/opendmtq/sso/callback/keycloak
```

The server's address, then an end of the service's own: a second Keycloak has `keycloak-2`. Every service is registered
with its own, letter for letter. Some take only certain ones:

| Service | Takes |
| :--- | :--- |
| Microsoft Entra ID | Addresses that start with `https` |
| Google | Addresses that start with `https` and have a domain name of the internet |
| The others | Any, `http://192.168.1.10:8791/...` too |

Each of them takes `localhost`. The step says so where the server's address does not fit, with the way to
[HTTPS](internet.md#https) and to the server's address.

## The services

What to press there, and what to copy here. The names are those of the services' own pages in December 2026.

### Keycloak

In the realm of the people:

1. **Clients**, **Create client**: the type **OpenID Connect** and a **Client ID**, `opendmtq` for one. **Next**.
2. **Client authentication** on, **Standard flow** alone ticked. **Next**.
3. **Valid redirect URIs**: the redirect address. **Save**.
4. **Credentials**: the **Client Secret**, to copy.
5. For groups: **Client scopes**, `opendmtq-dedicated`, **Configure a new mapper**, **Group Membership**. Its **Token
   Claim Name** is `groups`, and **Add to ID token** is on.

| Here | From there |
| :--- | :--- |
| Keycloak address | What is in front of `/realms/` or `/admin/` in its addresses: `https://auth.example.com`. An address of the realm copied whole is as good |
| Realm | The realm's name |
| Client ID, Client secret | As above |

With **Full group path** on in the mapper, a group is named by its path: `admins` here is the group `/admins` at the
top, and a group within another is written whole, `/staff/admins`.

### Microsoft Entra ID

In the [Microsoft Entra admin center](https://entra.microsoft.com):

1. **Entra ID**, **App registrations**, **New registration**: a name, and **Single tenant only** for your organization's
   own people. **Register**.
2. **Overview**: the **Application (client) ID** and the **Directory (tenant) ID**, to copy.
3. **Authentication**, **Add Redirect URI**, **Web**: the redirect address. **Configure**.
4. **Certificates & secrets**, **New client secret**: its **Value**, to copy. It shows only now; the Secret ID beside it
   is another thing.
5. For groups: **Token configuration**, **Add groups claim**, **Security groups** or **Groups assigned to the
   application**.

| Here | From there |
| :--- | :--- |
| Directory (tenant) ID | As above |
| Application (client) ID, Client secret (its Value) | As above |

Entra ID names a group by its **Object ID** (on the group's page), so that is what goes into the fields for groups here.
For a person in more than two hundred groups it names none; then a sign-in that depends on a group says so, and **Groups
assigned to the application** keeps the list short. A client secret ends on the day chosen when it was made: a new one
goes into **Change**, **How it is reached**.

### Google

In the [Google Cloud console](https://console.cloud.google.com), in a project of yours:

1. **Google Auth Platform**: its first steps once (the app's name, an e-mail address), with the **Audience**
   **Internal** for the people of your Google Workspace, or **External**.
2. **Clients**, **Create client**, **Web application**; under **Authorized redirect URIs** the redirect address.
   **Create**.
3. The **Client ID** and the **Client secret**, to copy. The secret shows only now.

| Here | From there |
| :--- | :--- |
| Client ID, Client secret | As above |

Google's accounts are the whole world's, so a new Google service starts with **Only accounts linked on the Accounts
page**: you make the account and link it ([an account that is there already](#an-account-that-is-there-already)).
**People of one company domain** lets in those of one Google Workspace domain and makes their accounts. Google gives no
groups, so admin rights come from the Accounts page.

### Authentik

In its admin interface:

1. **Applications**, **Applications**, **New Application**: a name and a **Slug**, `opendmtq` for one.
2. The provider type **OAuth2/OIDC**: an **Authorization flow** (`default-provider-authorization-implicit-consent`, or
   the one with `explicit-consent`, which asks each person whether they agree), **Client type** **Confidential**, the
   redirect address under **Redirect URIs** with the type **Authorization**, and a **Signing Key** (the self-signed
   certificate Authentik comes with will do). Without one it signs with the secret, which this server does not take.
3. **Applications**, **Providers**, the new one: its **Client ID** and **Client Secret**, to copy.

| Here | From there |
| :--- | :--- |
| Authentik address | `https://auth.example.com` |
| Application slug | The slug |
| Client ID, Client secret | As above |

Its groups come with it, by their names: those a person is in themselves. Where a group is within another, both are named
here.

With **Signing out signs out of the service too**, the provider's **Invalidation flow** (**Advanced flow settings**) is
`default-invalidation-flow`, and no address of the type **Post Logout** is registered: people are signed out there and
end on Authentik's own page.

### AD FS

On Windows Server 2016 and later, in **AD FS Management**:

1. **Application Groups**, **Add Application Group**, **Server application accessing a web API**: a name.
2. The **Client Identifier**, to copy; under **Redirect URI** the redirect address, **Add**.
3. **Generate a shared secret**: the secret, to copy. It shows only now.
4. **Configure Web API**: as **Identifier** the client identifier again, **Add**.
5. The access control policy: who may use it.
6. **Permitted scopes**: `openid`, `profile`, `email` and `allatclaims`.
7. For the name and the groups: the group's web API, **Issuance Transform Rules**, **Add Rule**, **Send LDAP Attributes
   as Claims** from **Active Directory**: `User-Principal-Name` as **UPN**, `Token-Groups - Unqualified Names` as
   **Group**.

| Here | From there |
| :--- | :--- |
| AD FS address | `https://adfs.corp.example` |
| Client ID, Client secret | The client identifier and the shared secret |

### Okta

In its Admin Console:

1. **Applications**, **Applications**, **Create App Integration**: **OIDC - OpenID Connect**, **Web Application**.
2. **Sign-in redirect URIs**: the redirect address. Under **Assignments**, who may use it. **Save**.
3. **General**: the **Client ID** and the **Client secret**, to copy.
4. For groups: **Sign On**, **OpenID Connect ID Token**, **Edit**: the **Group claims filter** `groups`, **Matches
   regex**, `.*`.

| Here | From there |
| :--- | :--- |
| Okta address | `https://company.okta.com`, or your own domain there |
| Client ID, Client secret | As above |

### Another OpenID Connect service

A client (an "application", a "relying party") there for a web application with a secret, the authorization code flow
and the redirect address. Its ID and secret go in here, with the **Issuer address**: the one that opens with
`/.well-known/openid-configuration` after it. The claim with a person's groups is `groups` unless **More settings**
names another; a dot goes into an object, as in `realm_access.roles`, and where the claim itself is an object, the names
in it are the groups. A service that gives groups for a scope of that name (Authelia, Dex) is asked for it where the
client may have it.

With **Signing out signs out of the service too**, the redirect address is registered a second time where a service has a
list of its own for it: **Post Logout URIs** in Zitadel, **Sign-out redirect URIs** in Okta.

In Zitadel the roles of a project are the groups: **Assert Roles on Authentication** is on in the project, and the claim
here is `urn:zitadel:iam:org:project:roles`.

A service on your own network may have an `http` address. One on the internet has `https`.

### Active Directory

1. An account to read the directory with, of no special rights: **New**, **User** in Active Directory Users and
   Computers, its password one that does not expire.
2. LDAPS on the domain controllers: they answer on port 636 as soon as they have a certificate for their names, from
   your domain's certificate authority (Active Directory Certificate Services) or another.

| Here | What it is |
| :--- | :--- |
| Address | A domain controller's name, `dc1.corp.example`. Several have commas between them: the next is asked while one is away |
| Service account | `dmtq@corp.example`, and its password |
| Certificate | The authority's, when the check stops at it: exported from the **Certification Authority** console, or from the **Trusted Root Certification Authorities** of any computer of the domain. A `.cer` file will do |

People sign in with their user name (`sena`), `sena@corp.example` or `CORP\sena`. Groups within groups count.

### OpenLDAP

| Here | What it is |
| :--- | :--- |
| Address | `ldap.example.com`, with **LDAPS** (port 636) or **StartTLS** (port 389). A directory is never asked without encryption |
| Service account | An entry that can read people and groups, by its whole name: `cn=reader,dc=example,dc=com`, and its password |
| Certificate | The authority's that signed the directory's own |

People are found by `uid`, and what never changes of them is `entryUUID`. Their groups come from `memberOf`, where the
directory keeps it, else from the groups that name them (`member`, `uniqueMember`, `memberUid`).

### FreeIPA

| Here | What it is |
| :--- | :--- |
| Address | `ipa.example.com` |
| Service account | A system account, `uid=opendmtq,cn=sysaccounts,cn=etc,dc=example,dc=com`, or a person's, `uid=reader,cn=users,cn=accounts,dc=example,dc=com`, and its password |
| Certificate | `http://ipa.example.com/ipa/config/ca.crt`, saved as a file |

A group is one under `cn=groups,cn=accounts`, by its name alone. Groups within groups count.

### 389 Directory Server

| Here | What it is |
| :--- | :--- |
| Address | `ldap.example.com`, with **LDAPS** or **StartTLS** |
| Service account | An entry that can read people and groups, by its whole name, and its password |
| Certificate | The authority's that signed the directory's own |

What never changes of a person is `nsUniqueId`.

### Another LDAP directory

As OpenLDAP. Under **More settings** are the places of the people and the groups, the filter that finds a person
(`{login}` is what they typed) and the attributes with their ID and with what never changes of them (`objectGUID`,
`entryUUID`, `ipaUniqueID`, `nsUniqueId`, or another that every person has once).

## People and their accounts

### Who can sign in

| **Who can sign in?** | New people |
| :--- | :--- |
| Everyone with an account at the service | Get an account at their first sign-in |
| Members of the groups named here | Get an account at their first sign-in. Everyone else is told that they cannot sign in |
| People of one company domain (Google) | Get an account at their first sign-in |
| Only accounts linked on the Accounts page | Get none |

The account that is made has the person's ID from there, without the domain: `sena@example.com` is `sena`. An ID here is
3 to 20 Latin letters, digits, dots, dashes and underscores, and where one is taken already the next has a number,
`sena-2`: nobody gets someone else's account by having the same name elsewhere. The account belongs to the person,
whatever they are called there later.

Such an account has no password here, and MY PAGE says where it is changed. **New password** on the Accounts page gives
it one. Someone who is disabled or locked at the service, or in none of its groups that may sign in, is told so at their
next sign-in; in the last case their other sign-ins here end with it. Disabling, deleting and banning work as with every
account.

### An account that is there already

**Accounts**, the account's **More**, **Link a sign-in service**. In a directory the person is looked up by their ID and
linked. For a service with a page of its own the step makes a link for the person: they open it, sign in there once, and
the account is theirs with both. The link works once, for a week. A person has one account, and an account one person at
each service; **Unlink** takes the link away.

### Groups

A group is written as the service names it, and the whole of its name counts:

| Service | A group's name |
| :--- | :--- |
| Keycloak | `admins`, or with whole paths `/admins` and `/staff/admins` |
| Entra ID | Its Object ID |
| Authentik, AD FS, Okta | Its name |
| A directory | Its name, `dmtq-admins`. Where two groups have that name, the step shows the place of each to choose from |

### Admin rights by group

**Group that gets admin rights**, in the step **People** once the service signs in to the admin pages: its members are
admins here from their next sign-in on, and who is taken out of it is none at theirs. Without a group there, the
Accounts page says who is an admin, as before.

What a group gave lasts for 30 days from the person's last sign-in through the service, so that someone who left and
never comes back keeps nothing. The account's line on the Accounts page has the service and the day. **Admin rights
without an end**, under its **More**, keeps them as if they were given there.

## When something does not work

- The service's tile says what is wrong and has the button that puts it right.
- **Test** goes through the check again. **Details** has the last sign-ins: who, when, where, and why one did not go
  through.
- What the person reads on the sign-in page is short, and says no more of the service than they need. The reason in full
  is in those last sign-ins, and the [log of changes](admin.md#the-pages) has who signed in with what.

| It says | What it is |
| :--- | :--- |
| Its certificate is signed by an authority this server does not know | The authority's certificate goes into the step of certificates: a file, or a path on the server PC |
| The redirect address is not registered there | The service has another one, or none: the address is on the tile and in **Change** |
| Its clock and this server's differ by more than 90 seconds | One of the two clocks is wrong |
| Too many failed sign-ins for a person | After four wrong passwords for one person in 30 minutes, wherever they were typed, a directory is not asked for that person until the time is over, so that nobody can lock them out of the directory from here |
| Not answering | Nobody waits for it: its people are told at once, and everyone else signs in as always |

## What changes later

- **The server's address** (another host name, port, or HTTPS): the redirect addresses change with it. A service's tile
  says so and shows the new one to register there; until then its people cannot sign in, and everyone else can.
- **The service's address, client or secret**: **Change**, **How it is reached**. The secret is typed again where the
  address is another computer's, as the old one is not sent there. Where the new address may be another service and
  accounts are linked to its people, the step asks: **The same service at a new address** keeps the links, **Another
  service** takes them away and the accounts stay.
- **Off** and on again keeps everything. **Remove** takes the service and its links; the accounts stay, and sign in with
  a password once they have one.
- **A backup** has the services and whose account is whose, the secrets encrypted with a key that stays on the server.
  Restored on a new server, a service says that its secret was saved on another server: it is typed again, once. A
  restore on a server in use leaves its services as they are now.
- **A move** to another database, or of the whole data folder, takes everything along.

## On the command line

`./opendmtq signin` (on Windows `OpenDMTQ.exe signin`) does all of it on the server PC, in the same words:

```sh
./opendmtq signin                           # every service: its state, where it signs in, who can
./opendmtq signin list Keycloak             # one of them: its settings, its last sign-ins
./opendmtq signin presets                   # what can be chosen, what each is asked, the address to register there

./opendmtq signin add keycloak --address https://auth.example.com --realm main --client-id opendmtq \
    --client-secret-file ~/secret --doors site launcher --who groups --group players
./opendmtq signin add ad --address dc1.corp.example --bind-dn dmtq@corp.example --ca corp-ca.cer \
    --doors site admin --admin-group dmtq-admins

./opendmtq signin test "Active Directory" --login sena
./opendmtq signin try Keycloak              # an address for one sign-in of your own
./opendmtq signin change Keycloak --address https://id.example.com --links keep
./opendmtq signin order Keycloak "Active Directory"
./opendmtq signin off Keycloak              # on, remove
./opendmtq signin link sena "Active Directory" --login sena.kim
./opendmtq signin unlink sena "Active Directory"
```

A service is tested before it is kept (`--no-test` leaves that out, `--only-test` keeps nothing). A secret comes from a
file's first line or is typed unseen, and is never an argument. On a terminal, what was left out is asked. `./opendmtq
signin add --help` has every setting.

On Kubernetes the admin pages and the API do all of it.

## With the API

Every action has its route under `/opendmtq/api/v1/sign-in/`: the services to choose from, adding, changing, testing,
trying, the order, on and off, removing, and the accounts' links ([the API](api.md#sign-in)). No answer has a secret.

## What is kept, and how it is protected

The services, their secrets (encrypted), whose account is whose and the last sign-ins (30 days) are in the server's
[database](database.md). No page, answer, log or backup shows a secret, and no token of a service is kept. What a
sign-in goes through, and what each part may see of it, is in [the architecture](architecture.md#security-model).
