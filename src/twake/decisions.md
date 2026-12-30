# Decisions

Decisions taken on the Twake image of Docs (the `twake` app and the front image), oldest first. Append only: a decision that changes gets a new entry that replaces the old one and cites it. Entry format: the `twake-decisions` skill of [linagora/twake-guidelines](https://github.com/linagora/twake-guidelines/blob/main/skills/twake-decisions/SKILL.md).

Categories: UX, UI, Product, Architecture, Infra, Tech.

## 2026-12-01, [Architecture] A move between drives poses the grant entered with the members it carries

- Decision: the move gesture takes `arrived.members` and `arrived.members_as_of`, the members of the drive entered as the stack read them. Docs writes them on the grant of that drive as the complete list at that date, before it takes back the grant of the drive left, in one recompute. Without them it takes the last complete list another document of the drive got.
- Decided by: Crash-- (CTO)
- Why: a member of both drives keeps her access, without a cut nor a second sharing e-mail, also when the drive entered holds no other document yet.
- Scope: `POST /twake/documents/{id}/gestures/apply/`, field `move`. A list older than the one the grant has changes nothing, as for `PUT /twake/grants/{id}/members/`.

## 2026-12-01, [Product] An administrator through a grant does not give herself a direct role

- Decision: a person whose rights on a document come from a group or a drive, with no direct role of administrator or owner, cannot set her own role, neither through the access route of Docs nor by sharing the document with herself: Docs answers 403 `own_role_from_grant`. Her access follows the grant. A direct administrator still sets her own role.
- Decided by: Crash-- (CTO)
- Why: a role written on her own line would outlive the grant, and so the drive or the group, that gave her the right to write it.
- Scope: `PATCH /api/v1.0/documents/{id}/accesses/{id}/` on her own access, `POST /api/v1.0/documents/{id}/accesses/` for herself and `POST /api/v1.0/twake/documents/{id}/accesses/` to her own e-mail, on the document and its subpages: a role from a grant at any level of the tree, with no direct role of administrator or owner at any level, is refused. The move of such a page (`POST /api/v1.0/documents/{id}/move/`) is refused too when it leaves the tree of the document the grant is on: moved under her own document, another drive or her root, the page would stay hers after the grant. A move that stays in that tree is allowed, she tidies the drive (extended by Crash-- (CTO), 01/12).

## 2026-12-01, [Product] Sharing reaches other organisations, finding people does not

- Decision: a document is shared by e-mail with anyone, in any organisation, and anyone who knows the address of a document may ask for access to it. Docs suggests no person of another organisation: its user search (`GET /api/v1.0/users/`, in every form of its router) answers an empty list, and the share dialog suggests people from the contacts of the Workplace only.
- Decided by: Crash-- (CTO)
- Why: one Docs serves every organisation. Knowing an address is enough to share or to ask, as with an e-mail; a search across organisations would list people one does not know.
- Scope: the user search of Docs is closed by the twake app, without a change to Docs. Invitations and access requests are left as Docs makes them.

## 2026-12-01, [Architecture] The state of a drive is given once for all its grants

- Decision: the side service gives the complete list of the members of a drive in one call, `PUT /twake/grants/members/`, for every grant of that drive. A grant whose members the list does not change only takes the date of the list (`members_as_of`), without recomputing the accesses of its document; the others are written as by `PUT /twake/grants/{id}/members/`, and only they are reported.
- Decided by: agent (orchestrator), to be confirmed by Crash-- (CTO), on a measure of docs-drive (a drive of 146 documents took 36 s per state)
- Why: a state of a drive comes on every change of the drive and every night; its cost now follows the documents whose members change, not every document of the drive.
- Scope: an unchanged list no longer recomputes the accesses of the documents of the drive; the night pass does (next entry).

## 2026-12-01, [Architecture] The night pass recomputes the accesses of every document with grants

- Decision: after asking the state of every drive, the night pass of the side service calls `POST /twake/grants/recompute/` by batches of at most 200 documents, each document in its own transaction, until `next` is null. The accesses are brought back to what the grants give, without the sharing e-mail, and the pass logs how many were restored and removed.
- Decided by: agent (orchestrator), to be confirmed by Crash-- (CTO)
- Why: an access removed or changed outside the grants comes back within a night, though an unchanged list of members no longer recomputes.
- Scope: the time of the pass is bounded by `activeDeadlineSeconds` of its CronJob (3600 s in the chart); a batch is the batch size of the side service.

## 2026-12-02, [Architecture] The grant of a drive on a document created there is posed against a proof

- Decision: a document created with a placement gets a number used once, given with its creation event. The grant of the drive is posed only with that number, which the event of the creation of its pointer brings back, or with the key of a copy on that copy. It is used up by the grant, by a pointer created out of a drive, by a move, by a move under another document, and when the creator is no longer the owner. `POST /twake/documents/{id}/grants/` answers 403 `no_proof` otherwise.
- Decided by: agent (orchestrator), to be confirmed by Crash-- (CTO)
- Why: a drive gets a document from its creation there, or from a move its people are judged for, and from nothing else.
- Scope: the admin route of the grants. The grants of groups and the moves are unchanged.

## 2026-12-01, [Infra] Releases are tagged after the upstream version of Docs

- Decision: a release tag is `v<upstream Docs version>-twake.<n>`, for example `v6.0.4-twake.1`. `n` starts at 1 for each upstream version.
- Decided by: Crash-- (CTO)
- Why: the tag says which Docs the images carry, and never takes the name of an upstream tag.
- Scope: the `Twake` workflow publishes `twake-docs-backend` and `twake-docs-frontend` under the tag name.

## 2026-12-01, [Tech] Next.js follows the upstream version

- Decision: the front keeps the Next.js version of the upstream Docs it is based on (16.4.3 for v6.0.4). It moves up with the rebase on the next Docs version, not on its own.
- Decided by: Crash-- (CTO)
- Why: the front stays the upstream front plus the Twake layer, so each rebase on Docs stays small.
- Scope: `src/frontend`. Local builds keep `__NEXT_AGENT_UPGRADE=security`: it only turns on the upgrade check of Next.js during the build and leaves the output unchanged. The CI does not set it.

## 2026-12-09, [Architecture] Docs in Drive is the docsng app, published from this repository

- Decision: the Workplace app of Docs in Drive has the slug `docsng`, a new standalone app, and the `docs` app stays as it is. Its manifest lives in `manifest/` and is published by `publish-manifest.yml` on a `docsng-vX.Y.Z` tag. It opens the Docs named by the flag `docsng.embedded-app-url`.
- Decided by: Crash-- (CTO)
- Why: the `docs` app keeps working for the instances that have it, and the manifest is released with the Docs it describes.
- Scope: `manifest/`, `.github/workflows/publish-manifest.yml`, the slug of the Twake bar. The stack config gives the token exchange of the Docs client to `registry://docsng`.

## 2026-12-10, [Architecture] Docs asks the side service whether a shared group exists

- Decision: before it poses a group grant, Docs asks the side service (`TWAKE_SIDE_SERVICE_URL`, `TWAKE_SIDE_SERVICE_TOKEN`) instead of ldap-rest. A no is a 400 `unknown_group`, anything else a 503 `directory_unavailable`.
- Decided by: Crash-- (CTO) for Docs not calling ldap-rest; agent (orchestrator) for the route, to be confirmed by Crash-- (CTO)
- Why: only the side service holds the HMAC key of ldap-rest.
- Scope: the group grant of `POST .../grants/`. The side service is deployed first.

## 2026-12-10, [Architecture] Other apps create and open documents through the CREATE and OPEN intents

- Decision: docsng declares CREATE and OPEN on `application/vnd.twake.docs`. `/create/` takes a title and a markdown content, creates the document with `POST /twake/documents/` and gives back its id and address; it shows no form. `/open/` takes the address of a document of this Docs and shows it alone: its title, its editor, « Open in a new tab », and the access request when the user has no access; nothing in the frame leads to another page of Docs. Both pages may be framed by the same origins as `/share/`; the page of a document itself still refuses any frame.
- Decided by: Crash-- (CTO) for creating from Chat and opening its links in Chat; agent (orchestrator) for the contract, to be confirmed by Crash-- (CTO)
- Why: the app asking (Chat) knows neither the API nor the address format of Docs, and the content reaches Docs through the frame, never through the stack.
- Scope: `content` is converted by the converter of Docs and seeded through yhub in the transaction of the creation, at most 100 000 characters. A document created this way has no placement: the side service files it as one created in Docs.

## 2026-12-23, [Product] The pointers of docsng land in a "Docs" folder

- Decision: the manifest of docsng declares `magic_folder: "Docs"`, the folder at the root of a Drive where cozy-stack puts a personal pointer that names no folder. The name is not translated: Docs is the name of the product.
- Decided by: agent, to be confirmed by Crash-- (CTO).
- Why: cozy-stack takes this folder from the manifest of the app that declares the pointer type, without a fallback, so without it no personal pointer is created. "Docs" is the folder the side service already names by default (`POINTER_FOLDER`) and the one the test stacks use.
- Scope: `manifest/manifest.webapp`. cozy-stack creates the folder at the first pointer, keeps its id and never renames it; a folder of the same name already there is left alone and the new one is named "Docs (1)".

## 2026-12-29, [Architecture] The double message of a creation from Drive is fixed at its source

- Decision: the double message of a creation from Drive is fixed at its source. The repair in the stack stays, as a safety net.
- Decided by: Crash-- (CTO), 2026-12-29
- Why: the access of the creator could reach the stack first, and the stack then drops the folder and the proof of the creation.
- Scope: creations from Drive ([linagora/cozy-stack#5752](https://github.com/linagora/cozy-stack/pull/5752#issuecomment-8163568891)).

## 2026-12-29, [Architecture] The access of the creator says the document was placed

- Decision: the `access.created` of a document created with a placement carries `placed: true`. It carries neither the folder nor the proof.
- Decided by: an agent session (Claude Code), 2026-12-29, to be confirmed by Crash-- (CTO)
- Why: the proof is used once, and only the side service needs to know that a creation follows.
- Scope: `POST /twake/documents/` with a placement. A side service that does not know the field drops it. Docs and the side service deploy in any order, after linagora/cozy-stack#5752: once both have the mark, a stack without it refuses the only command of the creation.

## 2026-12-28, [Architecture] A member of a drive is recognised by their instance, then by their e-mail

- Decision: a member of a shared drive is matched by the host of their instance, then by their e-mail when one of the two has no instance; a member without an e-mail gets the documents too, and an e-mail never gives access to the account of another instance. A removal takes the row of its e-mail and leaves the one the same instance has under another e-mail. An e-mail told on another instance takes the access of the former one. The address of an instance is never given to another person, so the row of a member stands for one person only.
- Decided by: the instance, then the e-mail, and the removal of each revoked e-mail: Crash-- (CTO), [linagora/cozy-stack#5754](https://github.com/linagora/cozy-stack/pull/5754#issuecomment-8163047182) and [linagora/cozy-stack#5768](https://github.com/linagora/cozy-stack/pull/5768). The e-mail told on another instance: an e-mail is unique, Crash-- (CTO), 2026-12-30. The address never given again: Crash-- (CTO), 2026-12-30.
- Why: a member invited by their Twake address alone has no e-mail, and an e-mail is unique: told on another instance, it is the same person, who changed instance.
- Scope: the member routes of the grants of a shared drive, and the leave refusal of the twake app.
- Limit: the address of an instance is treated as fixed, a change of it is not handled (Crash-- (CTO), 2026-12-30). If one changes, a drive that names its person at the new address gives her nothing until she signs in to Docs there, since her e-mail is then that of an account on another instance. Her sign-in at the new address gives her the documents of the drives that name her by it. A drive that still names her at the former address gives her nothing after that sign-in.

## 2026-12-30, [Architecture] The end of a drive of a person makes its owner's access her own

- Decision: `PUT /twake/grants/members/` takes `owner` beside the list of a drive. When that list takes her off a grant, the access or the invitation the grant gave her becomes a direct one, at the role of the grant.
- Decided by: an agent session (Claude Code), 2026-12-30, to be confirmed by Crash-- (CTO)
- Why: the ended state of a drive lists no member, and the owner still has the drive's documents. Docs gives the owner the role of the grant (editor) because a Docs document already has its own owner, while Grist gives her the workspace as owner (Grist decision of 2026-12-25).
- Scope: `shared_drive` grants. The owner is recognised as a member is, by their instance then by their e-mail, and may be named without an e-mail (an agent session (Claude Code), 2026-12-30, to be confirmed by Crash-- (CTO)). A replayed or older list, or a later one once she is off the grant, gives nothing. A role another grant gives her goes with that grant. A migration adds `previous_role` to `twake_managed_invitation`, with a database default, so the previous code still writes there.
- Limit: the owner keeps only what a grant row of hers gave. When the end of a drive arrives before the first state of that drive has written its members (no row names her yet), she gets nothing from it: giving an access without the trace of a first list could give back to a replay what she lost since. Grist differs here: it gives her the access, with a dated trace that a replay does not repeat (an agent session (Claude Code), 2026-12-30, to be confirmed by Crash-- (CTO)).
- Limit: for an owner without a Docs account, what stays is an invitation, and it lasts from when it was made, 30 days by default (`TWAKE_INVITATION_VALIDITY_DURATION`), like any invitation. If she first signs in after that, she gets nothing from it (an agent session (Claude Code), 2026-12-30, to be confirmed by Crash-- (CTO)).

## 2026-12-30, [Architecture] Docs follows a person to their new e-mail

- Decision: when the directory says a person's e-mail changed, the account, the rows of the grants (groups and drives) and the direct invitations take the new e-mail, in one transaction. The change is kept: a member list, a change or an account creation that names a former e-mail is read at the new one, following A to B to C. A change older than the one known for that e-mail, or given again, does nothing; one dated more than five minutes ahead of the clock of Docs is refused (400). The member routes of the grants and a move into a drive hold the changes until they commit, so a change told meanwhile waits for them; a full list of a source reads them again for each batch. Two accounts, one on each e-mail, are never merged: 409, and nothing is written. The direct invitations become accesses when the person has an account (the stronger role wins, an expired one is left). Without an account, the invitations of one document become one, the newest, at the strongest role of the valid ones; one a grant made to the new e-mail gives way to it, and the grant takes the role back at the account creation. Those of a grant follow its rows.
- Decided by: Docs, Grist and the drives follow a change of e-mail, announced by the existing member updated message (`b2b.member.updated`), which carries the former e-mail (`previousEmail`); an e-mail is held by one person at a time, and an instance address is never given again: Crash-- (CTO), 2026-12-30. The table of changes, the key by the former e-mail, the invitations, the 409 on an account creation of another sub, the refusal of a date ahead, the hold on the changes, the reading of the members a move brings and the limits below: an agent session (Claude Code), 2026-12-30, to be confirmed by Crash-- (CTO).
- Why: the sub of a sign in is not always the directory identifier, so the former e-mail is the key; and a drive whose owner is on another stack keeps naming the former e-mail.
- Limit: an account creation at a former e-mail whose sub is not the one of the account it leads to is refused (409) and writes nothing. What to do then is not decided yet.
- Limit: once a change is known, the removal of the former e-mail of a drive member, told alone, is read at the new one and removes the member, also when the drive still holds them under the new e-mail. The next full list gives the access back. The reason: the owner of a drive on another stack may only know the former e-mail, and that removal must take the member out.
- Scope: `POST /twake/users/email/`, and every service route of the app that names a person by e-mail reads it at the current one: the account creation, the member routes of the grants, the members a move into a drive brings, the managed accesses, the user settings and the author of a gesture or a copy. The entry points only read and are left as they are. A route a person calls in their session never reads the changes: the share by e-mail stays an invitation to the e-mail typed, so that whoever types a former e-mail neither learns the new one nor gives an access to someone they did not name (an agent session (Claude Code), 2026-12-30, to be confirmed by Crash-- (CTO)). An invitation a person makes in Docs to the former e-mail after the change is not read at the new one (core route).

## 2026-12-31, [Architecture] The direct role an invitation of a grant holds follows the new e-mail

- Decision: at a change of e-mail, an invitation of a grant that holds a direct role becomes a direct invitation at that role, then moves with the other direct invitations.
- Decided by: an agent session (Claude Code), 2026-12-31, to be confirmed by Crash-- (CTO), after the review of linagora/twake-docs#20 by doubleface.
- Why: the owner of an ended drive without a Docs account keeps her role of the drive on the invitation of another grant, and it is hers at her new e-mail too.
- Scope: `POST /twake/users/email/`. The invitations of a grant without a direct role still follow their rows.
- Limit: until her account is created, the invitation shows the direct role, also when the grant gives a stronger one. The grant takes its role back at the account creation.
