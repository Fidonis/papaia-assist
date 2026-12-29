"""Error and reason catalogue (AR-15): one code, one English text, translated via gettext.

Codes are stable identifiers in logs, journals and API answers. The English
text is the message id; `locale/<lang>/LC_MESSAGES/messages.po` translates it.
"""

from __future__ import annotations

from types import MappingProxyType

from app.i18n.catalog import translate

_GATE_REASONS = (
    "stopped",
    "forbidden",
    "not_in_mandate",
    "tool_schema_changed",
    "audience",
    "data_class",
    "recipient",
    "rate_limited",
    "level_off",
)

CATALOG = MappingProxyType(
    {
        "ASSIST-APPOINTMENT-ATTENDEE": "An appointment with an external person has exactly one "
        "external attendee.",
        "ASSIST-APPROVAL-CHANNEL": "This channel cannot carry an approval; please use the "
        "approval page.",
        "ASSIST-APPROVAL-CODE": "The one-time code does not match.",
        "ASSIST-APPROVAL-HASH": "The parameters changed; a new approval is needed.",
        "ASSIST-APPROVAL-PATH-B-OFF": "Free-form mail to external recipients needs the approval "
        "page.",
        "ASSIST-APPROVAL-PERSON": "Only the person asked can decide this approval.",
        "ASSIST-APPROVAL-UNKNOWN": "The approval is unknown or was already decided.",
        "ASSIST-ASSISTANT-NAME": "The assistant needs a name.",
        "ASSIST-ASSISTANT-PRINCIPAL": "An assistant has exactly one principal: a person, a team "
        "or a function.",
        "ASSIST-ASSISTANT-RESPONSIBLE": "An assistant needs a responsible person.",
        "ASSIST-BLOCK-FIELD": "Only the fixed fields of the building block can be filled.",
        "ASSIST-BLOCK-RATE": "The daily limit of the building block is reached.",
        "ASSIST-BLOCK-RECIPIENT": "A building block answers only the checked sender.",
        "ASSIST-BLOCK-UNAPPROVED": "The building block is not approved.",
        "ASSIST-BLOCK-VALUE": "A value does not fit its field.",
        "ASSIST-BREAKGLASS-ROLE": "Emergency access needs the emergency access role.",
        "ASSIST-BREAKGLASS-SECOND": "Emergency access is confirmed with a reason by a person "
        "with the confirming role; while four eyes are on, by a second person.",
        "ASSIST-BREAKGLASS-TERMS": "Emergency access needs a reason and lasts 1 to 240 minutes.",
        "ASSIST-CASE-CEILING": "This channel may not carry the data class of the case.",
        "ASSIST-CONNECTIONS-INVALID": "The account is not complete or not valid.",
        "ASSIST-CONNECTIONS-NOT-FOUND": "This account does not exist or is not yours.",
        "ASSIST-CONNECTIONS-TARGET": "This server is not approved for you.",
        "ASSIST-CHANNEL-CONTRACT": "The channel event lacks a mandatory field.",
        "ASSIST-CHANNEL-NOT-DELIVERED": "The channel refused the message before delivery.",
        "ASSIST-CHANNEL-OFF": "This channel is not set up in this installation.",
        "ASSIST-CHANNEL-PARAMS": "The values of the message do not fit its code.",
        "ASSIST-CHANNEL-ROOM": "This room does not belong to the channel.",
        "ASSIST-CHANNEL-SENT": "The message was handed to the channel.",
        "ASSIST-CHANNEL-SIGNATURE": "The channel call could not be authenticated.",
        "ASSIST-CHANNEL-UNCLEAR": "It is unclear whether the channel delivered the message; it "
        "is not sent again.",
        "ASSIST-CLOCK-TIME": "This local time does not exist or exists twice; please choose it "
        "again.",
        "ASSIST-CONTENT-PRIVATE": "The contents of a personal assistant are visible only to its "
        "person.",
        "ASSIST-DELEGATION-CHAIN": "A delegation you received cannot be passed on.",
        "ASSIST-DELEGATION-ONE": "There is already an active delegation.",
        "ASSIST-DELEGATION-PERIOD": "A delegation lasts at most 90 days.",
        "ASSIST-DELEGATION-PERSON": "A delegation goes to exactly one other person.",
        "ASSIST-DELEGATION-RIGHTS": "Only your own rights that the deputy also holds can be "
        "delegated; the memory never.",
        "ASSIST-DISCLOSURE": "The assistant must be marked as AI assistant; this cannot be "
        "switched off.",
        "ASSIST-EXPLAIN-CEILING": "Your organisation's ceiling for this kind of action is "
        "level {level}.",
        "ASSIST-EXPLAIN-MODEL-FIT": "The model has not passed the fitness check, so level "
        "{level} is the highest.",
        "ASSIST-EXPLAIN-PERSONAL-LEVEL": "You set level {level} for this kind of action.",
        "ASSIST-EXPLAIN-TRUST": "The message came over a channel with too little trust for "
        "this kind of action.",
        "ASSIST-EXPLAIN-TWO-OF-THREE": "The conversation contains foreign content and private "
        "data, so effects on others need approval.",
        "ASSIST-EXPLAIN-WITHOUT-FLOW": "Without papaia Flow, level {level} is the highest.",
        "ASSIST-GATE-STOPPED": "An emergency stop is active for this step.",
        "ASSIST-GATE-FORBIDDEN": "This kind of action is never done by an assistant.",
        "ASSIST-GATE-NOT-IN-MANDATE": "The mandate of this assistant does not cover this step.",
        "ASSIST-GATE-TOOL-SCHEMA-CHANGED": "The tool has changed since the mandate was approved "
        "and is blocked until a new approval.",
        "ASSIST-GATE-AUDIENCE": "Not everyone in this room may see this source.",
        "ASSIST-GATE-DRAFT-OTHER-CONTENT": "This draft is only proposed: other content was read "
        "in the same step.",
        "ASSIST-GATE-DATA-CLASS": "The data class of this case is too high for this channel.",
        "ASSIST-GATE-RECIPIENT": "This recipient is not allowed for this step.",
        "ASSIST-GATE-RATE-LIMITED": "The hourly limit for this kind of action is reached.",
        "ASSIST-GATE-LEVEL-OFF": "This kind of action is switched off.",
        "ASSIST-GATE-INSTRUCTION": "Done on your instruction.",
        "ASSIST-GATE-READ": "Read.",
        "ASSIST-GATE-LEVEL-1": "Proposed in the conversation.",
        "ASSIST-GATE-LEVEL-2": "Prepared as a draft.",
        "ASSIST-GATE-LEVEL-3": "Waiting for approval.",
        "ASSIST-GATE-LEVEL-4": "Done; you can undo it within the undo window.",
        "ASSIST-GATE-LEVEL-5": "Done.",
        "ASSIST-GRANT-EXCHANGE": "The identity service refused the token for this target.",
        "ASSIST-GRANT-MISSING": "The standing grant for this target is missing or was revoked.",
        "ASSIST-IDENTITY-BROAD-ROLE": "Broad roles cannot be granted to an assistant.",
        "ASSIST-IDENTITY-NOT-OWNER": "Only the person responsible for the source can grant "
        "this role.",
        "ASSIST-IDENTITY-PERSONAL": "A personal assistant acts only with the rights of its person.",
        "ASSIST-CORE-EVENT-FOREIGN": "The event names a person other than its sender.",
        "ASSIST-CORE-EVENT-PERSON": "The event names no valid person.",
        "ASSIST-CORE-EVENT-SOURCE": "The event comes from an unknown source.",
        "ASSIST-INLET-ENVELOPE": "The event is not a valid CloudEvents envelope.",
        "ASSIST-INLET-REPLAY": "This webhook was delivered before.",
        "ASSIST-INLET-SIGNATURE": "The event is not signed by its source.",
        "ASSIST-INLET-WINDOW": "The event is outside the time window.",
        "ASSIST-LEVEL-ABOVE-CEILING": "This level is above the ceiling set by your organisation.",
        "ASSIST-LEVEL-ABOVE-MAXIMUM": "This level is above the maximum of the effect class.",
        "ASSIST-LEVEL-FORBIDDEN": "This kind of action is forbidden and cannot be switched on.",
        "ASSIST-MATRIX-NO-LINKS": "The Matrix channel needs account links of the platform.",
        "ASSIST-MANDATE-DISCLOSURE": "The AI disclosure cannot be switched off.",
        "ASSIST-MANDATE-SCHEMA": "The mandate does not match its schema.",
        "ASSIST-MANDATE-SELF-APPROVAL": "A change to a mandate needs the approval of another "
        "person.",
        "ASSIST-MANDATE-STRICT-LOCAL": "A strictly local mandate allows only local models, no "
        "third-party channels and no sending without approval.",
        "ASSIST-MANDATE-UNKNOWN-ACTION": "The mandate names an unknown kind of action.",
        "ASSIST-MANDATE-UNKNOWN-VERSION": "There is no such version of the mandate.",
        "ASSIST-MEETING-ORDER": "Tasks are handed out only after the minutes were approved.",
        "ASSIST-MEMORY-ASK": "Shall I remember this?",
        "ASSIST-MEMORY-BLOCKED-TOPIC": "I do not remember anything on this topic.",
        "ASSIST-MEMORY-CARD": "A card asks the person; nothing is stored without the answer.",
        "ASSIST-MEMORY-CARD-PROPOSED": "A card asks whether to remember this.",
        "ASSIST-MEMORY-CARD-SAVED": "The entry is stored; it can be changed or undone.",
        "ASSIST-MEMORY-CARD-SUGGESTED": "A card suggests remembering this.",
        "ASSIST-MEMORY-CARD-DELETE": "A card asks whether to delete this entry.",
        "ASSIST-MEMORY-LISTED": "The person's entries are shown to her.",
        "ASSIST-MEMORY-MANY": "More than one entry matches; nothing is deleted.",
        "ASSIST-MEMORY-NO-MATCH": "No entry of the person matches; nothing is deleted.",
        "ASSIST-MEMORY-FROM-CONTENT": "This comes from what was read, so nothing is remembered.",
        "ASSIST-MEMORY-INVALID": "The wish to remember holds exactly one text of 1 to 2000 "
        "characters.",
        "ASSIST-MEMORY-ONE-CARD": "One card to remember per message.",
        "ASSIST-MEMORY-SUGGEST-OFF": "Suggestions to remember are switched off.",
        "ASSIST-MEMORY-DERIVED": "Noted as derived; it expires unless you confirm it.",
        "ASSIST-MEMORY-FOREIGN-SOURCE": "I never learn from foreign content.",
        "ASSIST-MEMORY-OFF": "Your memory is switched off. The assistant remembers nothing "
        "and uses no stored entries. You can switch it on under 'Memory' in My area.",
        "ASSIST-MEMORY-OTHER-PERSON": "I do not remember anything about other persons.",
        "ASSIST-MEMORY-STORED": "I will remember that. You see it under 'Memory' in My area; "
        '"forget that" deletes it.',
        "ASSIST-MEMORY-DIRECT-ONLY": "I only remember things in our direct conversation.",
        "ASSIST-MEMORY-FORGOTTEN": "I have deleted that.",
        "ASSIST-MEMORY-NOTHING": "I remember nothing from this conversation.",
        "ASSIST-METRICS-AUTH": "The metrics need their token.",
        "ASSIST-METRICS-LABEL": "A metric label must be a reason code of the module.",
        "ASSIST-MODEL-BUDGET": "Today's model budget of this assistant is used up. Please try "
        "again tomorrow or ask the administration.",
        "ASSIST-MODEL-DATA-CLASS": "This model may not see data of this class.",
        "ASSIST-MODEL-FAILED": "The language model did not answer.",
        "ASSIST-MODEL-INVALID": "The language model gave an answer that cannot be used.",
        "ASSIST-MODEL-KEY": "The language model service refused this module's key; please ask "
        "the administration.",
        "ASSIST-MODEL-RATE": "Too many requests to the language model; please wait a moment.",
        "ASSIST-MODEL-REQUEST": "This request to the language model is not allowed.",
        "ASSIST-MODEL-ROUTE-CLASS": "The platform names no valid data class for the language "
        "model in use, so Assistant does not use it. Please tell the administration.",
        "ASSIST-MODEL-TIMEOUT": "The language model did not answer in time.",
        "ASSIST-MODEL-UNFIT": "The model in use is not suitable for conversations with "
        "functions. Remembering and reminders by buttons keep working; the administration "
        "sees what the model lacks.",
        "ASSIST-MODEL-UNKNOWN": "This model is not configured.",
        "ASSIST-MODEL-UNREACHABLE": "The language model service cannot be reached.",
        "ASSIST-NAME-INVALID": (
            "Please choose a short, plain name of 2 to 24 letters that is neither"
            " a person's name nor sounds like an office of the company."
        ),
        "ASSIST-NAME-RESERVED": "This name is reserved for a team or function assistant.",
        "ASSIST-OUTPUT-DATA-CLASS": "The answer was not sent: its data class is too high for "
        "this channel.",
        "ASSIST-OUTPUT-OK": "Checked.",
        "ASSIST-OUTPUT-REFERENCE-REMOVED": "A link or address that does not come from an allowed "
        "source was removed.",
        "ASSIST-OUTPUT-SOURCE-OUTSIDE-PROFILE": "The answer was not sent: it used a source this "
        "room may not see.",
        "ASSIST-OWN-AREA-DELETE": "Nothing is deleted in your own area.",
        "ASSIST-OWN-AREA-FOLDER": "The assistant moves mail only into folders you designated, "
        "never into trash, archive or spam.",
        "ASSIST-OWN-AREA-KIND": "This step would be visible to others and is not allowed in your "
        "own area.",
        "ASSIST-OWN-AREA-RATE": "The hourly limit for your own area is reached.",
        "ASSIST-OWN-AREA-RULE-FOREIGN": "Rules taken from incoming content are not stored.",
        "ASSIST-OWN-AREA-SCOPE": "Content of a mail can only affect that mail.",
        "ASSIST-OWN-AREA-UNDO-EXPIRED": "The journal keeps steps for 30 days only.",
        "ASSIST-PEER-AUTH": "The other assistant could not prove its identity.",
        "ASSIST-PEER-CARD": "The card of the assistant is not signed by this installation.",
        "ASSIST-PEER-DEPTH": "Requests between assistants may not be passed on further.",
        "ASSIST-PEER-INTENT": "This kind of request between assistants is not allowed.",
        "ASSIST-PEER-LOOP": "The exchange between the assistants was stopped because it kept "
        "going back and forth.",
        "ASSIST-PEER-OUTSIDE": "Only assistants of this installation can ask.",
        "ASSIST-PEER-RATE": "Too many requests from this assistant; please try again later.",
        "ASSIST-PEER-SCHEMA": "The request between assistants does not match its form.",
        "ASSIST-PROFILE-SCHEMA": "The company profile does not match its schema.",
        "ASSIST-PROFILE-UNKNOWN-VERSION": "There is no approved company profile.",
        "ASSIST-PROVIDER-ACTION": "The step is unknown to the assistant.",
        "ASSIST-PROVIDER-HASH": "The parameters differ from the approved ones.",
        "ASSIST-PROVIDER-USED": "This approved step was already carried out.",
        "ASSIST-READER-SCHEMA": "The reader's result did not match its schema and was dropped.",
        "ASSIST-RETENTION-SETTING": "A retention period can only be shortened, not extended "
        "beyond the limit.",
        "ASSIST-REVIEW-ROLE": "Only an editor of the target can review this change.",
        "ASSIST-REVIEW-SELF": "You cannot review your own proposal. Ask a second person with "
        "the editor role to review it.",
        "ASSIST-REVIEW-UNKNOWN": "The review task is unknown or was already decided.",
        "ASSIST-SIGNIN-FAILED": "Sign-in failed. Please start again.",
        "ASSIST-GRANT-FLOW": "The grant could not be completed. Please start again.",
        "ASSIST-DELEGATION-FLOW": "The delegation could not be granted. Please start again.",
        "ASSIST-DELEGATION-FRESH": "Please sign in again to grant the delegation.",
        "ASSIST-DELEGATION-GRANT": "The delegation was not granted.",
        "ASSIST-DELEGATION-LIFETIME": "The lifetime of delegations is not set correctly.",
        "ASSIST-DELEGATION-PURPOSE": "Assistant holds only its own purposes of a delegation.",
        "ASSIST-DELEGATION-UNREAD": "Your delegations cannot be read right now. Please try again "
        "later.",
        "ASSIST-DELEGATION-UNKNOWN": "This delegation does not exist.",
        "ASSIST-DELEGATION-UNAVAILABLE": "Delegations cannot be granted right now. Please try "
        "again later.",
        "ASSIST-GRANT-PERSON": "The confirmation belongs to another person.",
        "ASSIST-GRANT-CODE": "The identity provider did not confirm the grant.",
        "ASSIST-GRANT-IDP": "The identity provider does not answer as expected.",
        "ASSIST-GRANT-APPROVAL": "The approval request is unknown or has expired.",
        "ASSIST-GRANT-APPROVAL-PENDING": (
            "Please confirm on the page Connections that Assist may use your accounts."
        ),
        "ASSIST-GRANT-TOOLS": (
            "To use the released functions for you, Assistant needs your delegation. Grant it "
            "on the page “Delegation for Assistant” and tick the functions and workflows in "
            "the chat there. If you granted it on the page Connections before, renew it there."
        ),
        "ASSIST-WORKFLOW-CHANGED": "The workflow changed since it was offered.",
        "ASSIST-WORKFLOW-NOT-RELEASED": "The organisation has not released this workflow.",
        "ASSIST-WORKFLOW-REFUSED": "Flow refused to start the workflow.",
        "ASSIST-WORKFLOW-UNREACHABLE": "Flow does not answer right now.",
        "ASSIST-TURN-FAILED": "Something went wrong with your last message, so Assistant did not "
        "answer it. Check whether any of it is already done before you write it again.",
        "ASSIST-TOOLS-CHANGED": "The tool changed since the organisation released it.",
        "ASSIST-TOOLS-DENIED": "The target system did not give you access to this.",
        "ASSIST-TOOLS-FAILED": "The tool server reported an error.",
        "ASSIST-TOOLS-LIMIT": "The daily limit of tool calls is reached.",
        "ASSIST-TOOLS-NOT-RELEASED": "The organisation has not released this tool for you.",
        "ASSIST-TOOLS-PROTOCOL": "The tool server did not answer as expected.",
        "ASSIST-TOOLS-REFUSED": "The tool server refused the request.",
        "ASSIST-TOOLS-TOO-LARGE": "The answer of the tool server was too large.",
        "ASSIST-TOOLS-UNKNOWN": "This tool or server is not known, or cannot be offered.",
        "ASSIST-TOOLS-UNREACHABLE": "The tool server does not answer right now.",
        "ASSIST-TOOLS-WRITE": "A reading function is released only when you confirm that it "
        "only reads.",
        "ASSIST-TOOLS-CONFIRM": "This function changes something and runs only after you "
        "confirm its card.",
        "ASSIST-TOOLS-CARD": "This card is unknown or no longer valid. Nothing was changed.",
        "ASSIST-TOOLS-CARD-NONE": "No card can be shown for this change here.",
        "ASSIST-TOOLS-ONE-CARD": "One card to confirm per message.",
        "ASSIST-TOOLS-CARDS": "Too many changes are waiting for your confirmation. Nothing was "
        "changed.",
        "ASSIST-TOOLS-CHANNEL": "A change through a function needs a channel with sign-in.",
        "ASSIST-TOOLS-ROOM": "This answer is not available in this room.",
        "ASSIST-ROOM-UNKNOWN": "This room does not exist.",
        "ASSIST-ROOM-NAME": "A room needs a name of at most 80 characters.",
        "ASSIST-ROOM-MANAGER": "Only whoever manages the room can change its members.",
        "ASSIST-ROOM-MEMBER": "This person is already a member or cannot be added.",
        "ASSIST-ROOM-FULL": "A room has at most 25 members.",
        "ASSIST-ROOM-TEXT": "A message needs a text of at most 4000 characters.",
        "ASSIST-ROOM-REPEAT": "This message was already sent.",
        "ASSIST-ROOM-QUERY": "Please enter the full name or the full e-mail address.",
        "ASSIST-ROOM-NOBODY": "Nobody with exactly this name or address uses Assistant.",
        "ASSIST-ROOM-AMBIGUOUS": "Several people have this name; please use the e-mail address.",
        "ASSIST-ROOM-LOOKUP": "The search for people does not answer right now.",
        "ASSIST-ROOM-BUSY": "Too many searches for people in a short time; please try again "
        "in a few minutes.",
        "ASSIST-ROOM-CHECK-LIMIT": "Many questions in this room in a short time: this answer "
        "uses only content that everyone may see. Ask again in a minute for the full answer.",
        "ASSIST-ROOM-CATCHUP-DOWN": "The summary is not possible right now.",
        "ASSIST-ROOM-CATCHUP-BUSY": "Too many summaries of this room in a short time; please "
        "try again in a few minutes.",
        "ASSIST-ROOM-MEMORY-TEXT": "A room entry needs a text of at most 2000 characters.",
        "ASSIST-ROOM-MEMORY-ORIGIN": "This message is not part of this room.",
        "ASSIST-ROOM-MEMORY-FULL": "A room keeps at most 200 entries.",
        "ASSIST-ROOM-MEMORY-UNKNOWN": "This entry does not exist.",
        "ASSIST-ROOM-MEMORY-CHANGED": "Someone changed this entry meanwhile; please reload the "
        "page.",
        "ASSIST-ROOM-MEMORY-LOCKED": "You may not see the source of this entry, so you cannot "
        "change it.",
        "ASSIST-ROOM-REMINDER-TEXT": "A room reminder needs one line of at most five hundred "
        "characters.",
        "ASSIST-ROOM-REMINDER-TIME": "A room reminder needs a date and time between one minute "
        "and one year from now.",
        "ASSIST-ROOM-REMINDER-FULL": "A room has at most 50 planned reminders.",
        "ASSIST-ROOM-REMINDER-UNKNOWN": "This room reminder does not exist or is no longer "
        "planned.",
        "ASSIST-ROOM-REMINDER-WHEN": "The time of the room reminder could not be read; please "
        "name a date and a time.",
        "ASSIST-ROOM-INTENT-ONE": "One entry and one reminder for the room per message.",
        "ASSIST-ROOM-INTENT-INVALID": "The wish for the room needs exactly its text and, for a "
        "reminder, the time.",
        "ASSIST-ROOM-INTENT-SOURCE": "What was read for this message cannot be referenced in the "
        "room, so nothing is kept for it.",
        "ASSIST-ROOM-INTENT-NOTED": "The wish for the room is passed on to the room.",
        "ASSIST-TOOLS-BUSY": "The tool server takes no more questions right now; please try "
        "again later.",
        "ASSIST-TOOLS-CLASS": "The answer is more sensitive than this server is allowed for.",
        "ASSIST-DRAFT-QUALIFICATION": "You are not yet qualified to build private apps.",
        "ASSIST-DRAFT-UNAVAILABLE": "App drafts cannot be prepared right now.",
        "ASSIST-DRAFT-FAILED": "The app draft could not be prepared.",
        "ASSIST-NOTICE-AUDIENCE": "A notification of a workflow may only be shown to its "
        "person alone.",
        "ASSIST-NOTICE-ENVELOPE": "This is not a notification of a workflow.",
        "ASSIST-NOTICE-PERSON": "The notification names no person id of the identity provider.",
        "ASSIST-NOTICE-SHOWN": "The notification was shown to the person.",
        "ASSIST-NOTICE-SIGNATURE": "The notification of a workflow could not be authenticated.",
        "ASSIST-NOTICE-STOPPED": "Notifications of workflows are stopped right now.",
        "ASSIST-NOTICE-WINDOW": "The notification of a workflow is outside the time window.",
        "ASSIST-REMINDER-TEXT": "What should I remind you of? Please write one line of at "
        "most five hundred characters.",
        "ASSIST-REMINDER-WHEN": "When should I remind you? Please name a day and a time, for "
        'example "tomorrow at nine".',
        "ASSIST-REMINDER-PAST": "This moment has already passed. When should I remind you?",
        "ASSIST-REMINDER-LIMIT": "You have reached the highest number of {n} open reminders. "
        "Nothing was saved.",
        "ASSIST-REMINDER-REPEAT": "Repeating reminders are switched off here. Please name one "
        "moment.",
        "ASSIST-REMINDER-WHICH": "Which reminder do you mean? Please name a word of its text.",
        "ASSIST-REMINDER-CARD-PROPOSED": "A card asks whether to create this reminder.",
        "ASSIST-REMINDER-CARD-MOVE": "A card asks whether to move this reminder.",
        "ASSIST-REMINDER-INTENT-INVALID": "A wish about reminders needs exactly its fields: "
        "a text and the time as said, or a word of the reminder and the new time.",
        "ASSIST-REMINDER-INTENT-ONE": "One wish about reminders per message.",
        "ASSIST-REMINDER-INTENT-SOURCE": "A reminder names at most three sources; please "
        "write it in your own words.",
        "ASSIST-REMINDER-INTENT-CARD": "The person sees a card and decides; nothing is stored "
        "or moved yet.",
        "ASSIST-REMINDER-INTENT-NOTED": "The list of reminders is shown to the person.",
        "ASSIST-REMINDER-UNKNOWN": "This reminder no longer exists.",
        "ASSIST-REMINDER-STALE": "This reminder was changed in the meantime. Please open it again.",
        "ASSIST-REMINDER-NOT-NOW": "This is not possible for the reminder in its current state.",
        "ASSIST-REMINDER-ACTION": "There is no such action for a reminder.",
        "ASSIST-OCCASION-CONDITION": "Please choose a correspondent of the archive; a document "
        "type and a tag are optional.",
        "ASSIST-OCCASION-UNKNOWN": "You do not see this value in the archive. Please choose one "
        "of the list.",
        "ASSIST-OCCASION-MODE": "Please choose once or every time.",
        "ASSIST-OCCASION-HELD": "For a reminder on an occasion, Assistant needs your "
        "authorisation for occasions first.",
        "ASSIST-OCCASION-UNAVAILABLE": "Reminders on an occasion in the archive are not set up "
        "here.",
        "ASSIST-OCCASION-GONE": "The system this reminder watches is no longer installed.",
        "ASSIST-OCCASION-RUN": "Please name the run by its number in Flow.",
        "ASSIST-OCCASION-RUN-UNAVAILABLE": "Reminders on the end of a run are not set up here.",
        "ASSIST-TEST-RATE-LIMITED": "You have just requested several test messages. No further "
        "one was sent. Try again in 10 minutes.",
        "ASSIST-TEST-SENT": "The test message is in your conversation.",
        "ASSIST-TEST-STOPPED": "Assistant is stopped; no test message was sent.",
        "ASSIST-DUE-SIGNATURE": "The due event could not be authenticated.",
        "ASSIST-DUE-WINDOW": "The due event is outside the time window.",
        "ASSIST-DUE-REPLAY": "This due event was already taken.",
        "ASSIST-DUE-EVENT": "This is not a due event.",
        "ASSIST-DUE-DELIVERED": "The reminder was delivered.",
        "ASSIST-DUE-DONE": "There is nothing to deliver for this job.",
        "ASSIST-DUE-EARLY": "The job is not due yet.",
        "ASSIST-DUE-DEFERRED": "The reminder falls into the quiet hours of the person; it is "
        "delivered at their end.",
        "ASSIST-DUE-STOPPED": "Assistant is stopped; the reminder is delivered after the stop "
        "is lifted.",
        "ASSIST-GATE-CALLER": "This service may not make this call to the gate.",
        "ASSIST-GATE-REPLAY": "This call to the gate was already made.",
        "ASSIST-GATE-REQUEST": "The call to the gate is not valid.",
        "ASSIST-GATE-UNREACHABLE": "The gate does not answer right now.",
        "ASSIST-SOURCE-NOT-CONNECTED": "No account for this source is connected yet.",
        "ASSIST-SOURCE-UNAVAILABLE": "The connections of the platform do not answer right now.",
        "ASSIST-TOKEN-AUDIENCE": "The token does not carry exactly the target.",
        "ASSIST-TOKEN-EXPIRED": "The token has expired.",
        "ASSIST-TOKEN-ISSUER": "The token comes from an unexpected issuer.",
        "ASSIST-TOKEN-LIFETIME": "The token lives longer than allowed.",
        "ASSIST-TOKEN-PARTY": "The token was not issued to the gate.",
        "ASSIST-TOKEN-SUBJECT": "The token is not for the person of the grant.",
        "ASSIST-API-UNAUTHENTICATED": "Please sign in.",
        "ASSIST-API-FORBIDDEN": "You lack the role for this operation.",
        "ASSIST-API-UNAVAILABLE": "Sign-ins cannot be checked right now. Please try again in a "
        "few minutes.",
        "ASSIST-API-IDEMPOTENCY": "This idempotency key was used with a different request.",
        "ASSIST-API-IDEMPOTENCY-MISSING": "Write requests need an idempotency key.",
        "ASSIST-API-NOT-FOUND": "Not found.",
        "ASSIST-API-INVALID": "The request is not valid.",
        "ASSIST-USAGE-TOO-FEW": "Too few persons for an evaluation.",
        "ASSIST-ERASURE-JOURNAL": "Deleting is not possible right now because the erasure "
        "journal cannot be written. Please try again later.",
        "ASSIST-ERASURE-WRITTEN": "The line of the erasure journal is written.",
        "ASSIST-ERASURE-OFF": "This installation keeps no erasure journal.",
        "ASSIST-ERASURE-REQUEST": "This is not a request for a line of the erasure journal.",
        "ASSIST-SETTINGS-IF-MATCH": "Please send the version of the settings you read.",
        "ASSIST-SETTINGS-STALE": "The settings were changed in the meantime; please load them "
        "again.",
        "ASSIST-SETTINGS-INVALID": "Some settings do not fit; see the details.",
        "ASSIST-SETTINGS-MISSING": "This setting is missing.",
        "ASSIST-SETTINGS-UNKNOWN": "This setting does not belong to the group.",
        "ASSIST-SETTINGS-NOT-OFFERED": "This value is not offered here; your organisation has "
        "not released it.",
        "ASSIST-SETTINGS-CHANGED-ELSEWHERE": "The settings were changed in another window in "
        "the meantime. This page now shows the current values; please make your change again.",
        "ASSIST-SETTINGS-STEP-UP": "Please sign in again to allow more.",
        "ASSIST-DATA-UNAVAILABLE": "Your data cannot be read right now.",
        "ASSIST-TOOL-ARGUMENTS": "The arguments of this tool call do not match its schema.",
        "ASSIST-TOOL-TARGET": "This action may only concern an item of the person.",
        "ASSIST-TURN-CALL-LIMIT": "No more tool calls in this turn.",
        "ASSIST-VOICE-OFF": "Voice messages are not available here; please write instead.",
    }
)


def message(code: str, lang: str = "en") -> str:
    text = CATALOG.get(code, code)
    return translate(text, lang)


def gate_codes() -> list[str]:
    return [f"ASSIST-GATE-{r.upper().replace('_', '-')}" for r in _GATE_REASONS]
