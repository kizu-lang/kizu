---- MODULE h3_connection ----
EXTENDS Naturals, FiniteSets

CONSTANTS AllowEarlyData, AllowDuplicateControl, AllowIncreasingGoAway, KillOnStreamError

VARIABLES uni_streams, control_settings_seen, req_streams, goaway_id,
          conn_closed_error, stream_errors, last, previous_goaway

vars == <<uni_streams, control_settings_seen, req_streams, goaway_id,
          conn_closed_error, stream_errors, last, previous_goaway>>

Critical == {"Control", "QpackEnc", "QpackDec"}
Kinds == Critical \cup {"Grease"}
Requests == {0, 4}
Phases == {"WantHeaders", "Body", "TrailersDone", "Done", "Reset"}
StreamErrors == {"None", "H3_MESSAGE_ERROR", "H3_REQUEST_CANCELLED"}
ConnErrors == {"None", "H3_STREAM_CREATION_ERROR", "H3_CLOSED_CRITICAL_STREAM",
               "H3_MISSING_SETTINGS", "H3_FRAME_UNEXPECTED", "H3_ID_ERROR"} \cup StreamErrors

Init ==
    /\ uni_streams = [k \in Kinds |-> 0]
    /\ control_settings_seen = FALSE
    /\ req_streams = [r \in Requests |-> "WantHeaders"]
    /\ goaway_id = 8
    /\ previous_goaway = 8
    /\ conn_closed_error = "None"
    /\ stream_errors = [r \in Requests |-> "None"]
    /\ last = "Init"

OpenUni(k) ==
    /\ uni_streams[k] < 2
    /\ IF k \in Critical /\ uni_streams[k] # 0 /\ ~(k = "Control" /\ AllowDuplicateControl)
       THEN /\ conn_closed_error' = "H3_STREAM_CREATION_ERROR"
            /\ UNCHANGED uni_streams
       ELSE /\ uni_streams' = [uni_streams EXCEPT ![k] = @ + 1]
            /\ UNCHANGED conn_closed_error
    /\ last' = IF k \in Critical /\ uni_streams[k] # 0 THEN "Duplicate" ELSE "OpenUni"
    /\ UNCHANGED <<control_settings_seen, req_streams, goaway_id, previous_goaway, stream_errors>>

CloseCritical(k) ==
    /\ uni_streams[k] # 0
    /\ conn_closed_error' = "H3_CLOSED_CRITICAL_STREAM"
    /\ last' = "CloseCritical"
    /\ UNCHANGED <<uni_streams, control_settings_seen, req_streams, goaway_id,
                   previous_goaway, stream_errors>>

Settings ==
    /\ uni_streams["Control"] # 0
    /\ last' = IF control_settings_seen THEN "SecondSettings" ELSE "Settings"
    /\ conn_closed_error' = IF control_settings_seen THEN "H3_FRAME_UNEXPECTED" ELSE "None"
    /\ control_settings_seen' = TRUE
    /\ UNCHANGED <<uni_streams, req_streams, goaway_id, previous_goaway, stream_errors>>

ControlData ==
    /\ uni_streams["Control"] # 0
    /\ last' = IF control_settings_seen THEN "ControlData" ELSE "EarlyData"
    /\ conn_closed_error' = IF control_settings_seen THEN "H3_FRAME_UNEXPECTED"
                             ELSE IF AllowEarlyData THEN "None" ELSE "H3_MISSING_SETTINGS"
    /\ UNCHANGED <<uni_streams, control_settings_seen, req_streams, goaway_id,
                   previous_goaway, stream_errors>>

GoAway(id) ==
    /\ control_settings_seen
    /\ previous_goaway' = goaway_id
    /\ last' = "GoAway"
    /\ IF id <= goaway_id \/ AllowIncreasingGoAway
       THEN /\ goaway_id' = id
            /\ UNCHANGED conn_closed_error
       ELSE /\ conn_closed_error' = "H3_ID_ERROR"
            /\ UNCHANGED goaway_id
    /\ UNCHANGED <<uni_streams, control_settings_seen, req_streams, stream_errors>>

Advance(r, from, to) ==
    /\ req_streams[r] = from
    /\ from = "WantHeaders" => r < goaway_id
    /\ req_streams' = [req_streams EXCEPT ![r] = to]
    /\ last' = "Request"
    /\ UNCHANGED <<uni_streams, control_settings_seen, goaway_id, previous_goaway,
                   conn_closed_error, stream_errors>>

FailStream(r, error) ==
    /\ req_streams[r] \notin {"Done", "Reset"}
    /\ req_streams' = [req_streams EXCEPT ![r] = "Reset"]
    /\ stream_errors' = [stream_errors EXCEPT ![r] = error]
    /\ conn_closed_error' = IF KillOnStreamError THEN error ELSE "None"
    /\ last' = "FailStream"
    /\ UNCHANGED <<uni_streams, control_settings_seen, goaway_id, previous_goaway>>

Next ==
    /\ conn_closed_error = "None"
    /\ \/ \E k \in Kinds: OpenUni(k)
       \/ \E k \in Critical: CloseCritical(k)
       \/ Settings
       \/ ControlData
       \/ \E id \in Requests: GoAway(id)
       \/ \E r \in Requests:
              \/ Advance(r, "WantHeaders", "Body")
              \/ Advance(r, "Body", "TrailersDone")
              \/ Advance(r, "Body", "Done")
              \/ Advance(r, "TrailersDone", "Done")
              \/ \E e \in StreamErrors \ {"None"}: FailStream(r, e)

Spec == Init /\ [][Next]_vars

TypeOK ==
    /\ uni_streams \in [Kinds -> 0..2]
    /\ control_settings_seen \in BOOLEAN
    /\ req_streams \in [Requests -> Phases]
    /\ goaway_id \in Requests \cup {8}
    /\ previous_goaway \in Requests \cup {8}
    /\ conn_closed_error \in ConnErrors
    /\ stream_errors \in [Requests -> StreamErrors]
    /\ last \in {"Init", "OpenUni", "Duplicate", "CloseCritical", "SecondSettings",
                 "Settings", "ControlData", "EarlyData", "GoAway", "Request", "FailStream"}

CriticalStreamUniquenessAndPermanence ==
    /\ \A k \in Critical: uni_streams[k] <= 1
    /\ last = "Duplicate" => conn_closed_error = "H3_STREAM_CREATION_ERROR"
    /\ last = "CloseCritical" => conn_closed_error = "H3_CLOSED_CRITICAL_STREAM"

SettingsFirstOnControl ==
    /\ last = "EarlyData" => conn_closed_error = "H3_MISSING_SETTINGS"
    /\ last = "SecondSettings" => conn_closed_error = "H3_FRAME_UNEXPECTED"

GoAwayMonotonicNonIncreasing == goaway_id <= previous_goaway

StreamVsConnectionErrorIsolation ==
    /\ last = "FailStream" => conn_closed_error = "None"
    /\ last = "ControlData" => conn_closed_error = "H3_FRAME_UNEXPECTED"
    /\ \A r \in Requests: (stream_errors[r] # "None") = (req_streams[r] = "Reset")

NotReachedGreaseStreamIgnoredAndRequestDone ==
    ~(uni_streams["Grease"] > 0 /\ conn_closed_error = "None" /\ req_streams[0] = "Done")

NotReachedStreamErrorIsolatedWhileSiblingSucceeds ==
    ~(control_settings_seen /\ conn_closed_error = "None" /\
      stream_errors[0] = "H3_MESSAGE_ERROR" /\ req_streams[4] = "Done")

NotReachedGracefulGoAwayDrained ==
    ~(goaway_id = 4 /\ conn_closed_error = "None" /\ req_streams[4] = "Done")

====
