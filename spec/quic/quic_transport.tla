---- MODULE quic_transport ----
EXTENDS Naturals, Integers, FiniteSets

CONSTANTS PtoIgnoresAntiAmplification, ClientNoPtoWhenInflightZero, EarlyKeyUpdate

VARIABLES enc_level, keys_alive, addr_validated, bytes_rx, bytes_tx,
          in_flight, acked, lost, pto_count,
          send_stream_state, recv_stream_state, conn_max_data, stream_max_data,
          key_phase, key_update_in_progress, final_size, observed_end, observed_fin,
          final_size_error, hybrid, client_initials, flight_delivered,
          next_pn, loss_budget, amp_blocked, amp_unblocked

vars == <<enc_level, keys_alive, addr_validated, bytes_rx, bytes_tx,
          in_flight, acked, lost, pto_count,
          send_stream_state, recv_stream_state, conn_max_data, stream_max_data,
          key_phase, key_update_in_progress, final_size, observed_end, observed_fin,
          final_size_error, hybrid, client_initials, flight_delivered,
          next_pn, loss_budget, amp_blocked, amp_unblocked>>

Spaces == {"Initial", "Handshake", "Application"}
EmptySpaces == [s \in Spaces |-> {}]
PacketNumbers == 1..20
Datagram == 1200
ServerFlight == IF hybrid THEN 7 ELSE 2
ClientFlight == IF hybrid THEN 2 ELSE 1
HandshakeActive == enc_level \in {"Initial", "Handshake", "OneRtt"}
Confirmed == enc_level = "Confirmed"
AmplificationPermits == addr_validated \/ bytes_tx + Datagram <= 3 * bytes_rx
ClientInflight == Cardinality(in_flight.Initial)
Window == 2

Init ==
    /\ enc_level = "Initial"
    /\ keys_alive = {"Initial", "Handshake"}
    /\ addr_validated = FALSE
    /\ bytes_rx = 0 /\ bytes_tx = 0
    /\ in_flight = EmptySpaces /\ acked = EmptySpaces /\ lost = EmptySpaces
    /\ pto_count = 0
    /\ send_stream_state = "Ready" /\ recv_stream_state = "Recv"
    /\ conn_max_data = Window /\ stream_max_data = Window
    /\ key_phase = 0 /\ key_update_in_progress = FALSE
    /\ final_size = -1 /\ observed_end = 0 /\ observed_fin = FALSE /\ final_size_error = FALSE
    /\ hybrid \in BOOLEAN
    /\ client_initials = 0 /\ flight_delivered = 0
    /\ next_pn = 1 /\ loss_budget = 1
    /\ amp_blocked = FALSE /\ amp_unblocked = FALSE

SendInitial ==
    /\ enc_level = "Initial" /\ client_initials < ClientFlight
    /\ in_flight.Initial = {}
    /\ in_flight' = [in_flight EXCEPT !.Initial = {next_pn}]
    /\ next_pn' = next_pn + 1
    /\ UNCHANGED <<enc_level, keys_alive, addr_validated, bytes_rx, bytes_tx,
                    acked, lost, pto_count, send_stream_state, recv_stream_state,
                    conn_max_data, stream_max_data, key_phase, key_update_in_progress,
                    final_size, observed_end, observed_fin, final_size_error, hybrid,
                    client_initials, flight_delivered, loss_budget, amp_blocked, amp_unblocked>>

DeliverInitial ==
    /\ enc_level = "Initial" /\ ClientInflight > 0
    /\ bytes_rx' = bytes_rx + Datagram
    /\ client_initials' = client_initials + 1
    /\ in_flight' = [in_flight EXCEPT !.Initial = {}]
    /\ acked' = [acked EXCEPT !.Initial = @ \cup in_flight.Initial]
    /\ UNCHANGED <<enc_level, keys_alive, addr_validated, bytes_tx,
                    lost, pto_count, send_stream_state, recv_stream_state,
                    conn_max_data, stream_max_data, key_phase, key_update_in_progress,
                    final_size, observed_end, observed_fin, final_size_error, hybrid,
                    flight_delivered, next_pn, loss_budget, amp_blocked, amp_unblocked>>

StartFlight ==
    /\ enc_level = "Initial" /\ client_initials = ClientFlight
    /\ enc_level' = "Handshake"
    /\ UNCHANGED <<keys_alive, addr_validated, bytes_rx, bytes_tx,
                    in_flight, acked, lost, pto_count, send_stream_state, recv_stream_state,
                    conn_max_data, stream_max_data, key_phase, key_update_in_progress,
                    final_size, observed_end, observed_fin, final_size_error, hybrid,
                    client_initials, flight_delivered, next_pn, loss_budget, amp_blocked, amp_unblocked>>

SendFlight(probe) ==
    /\ enc_level = "Handshake" /\ flight_delivered < ServerFlight
    /\ in_flight.Handshake = {}
    /\ IF probe THEN amp_blocked /\ ~AmplificationPermits /\ PtoIgnoresAntiAmplification
       ELSE AmplificationPermits
    /\ bytes_tx' = bytes_tx + Datagram
    /\ pto_count' = IF probe THEN pto_count + 1 ELSE pto_count
    /\ in_flight' = [in_flight EXCEPT !.Handshake = {next_pn}]
    /\ next_pn' = next_pn + 1
    /\ UNCHANGED <<enc_level, keys_alive, addr_validated, bytes_rx,
                    acked, lost, send_stream_state, recv_stream_state,
                    conn_max_data, stream_max_data, key_phase, key_update_in_progress,
                    final_size, observed_end, observed_fin, final_size_error, hybrid,
                    client_initials, flight_delivered, loss_budget, amp_blocked, amp_unblocked>>

DeliverFlight ==
    /\ enc_level = "Handshake" /\ in_flight.Handshake # {}
    /\ flight_delivered' = flight_delivered + 1
    /\ in_flight' = [in_flight EXCEPT !.Handshake = {}]
    /\ acked' = [acked EXCEPT !.Handshake = @ \cup in_flight.Handshake]
    /\ UNCHANGED <<enc_level, keys_alive, addr_validated, bytes_rx, bytes_tx,
                    lost, pto_count, send_stream_state, recv_stream_state,
                    conn_max_data, stream_max_data, key_phase, key_update_in_progress,
                    final_size, observed_end, observed_fin, final_size_error, hybrid,
                    client_initials, next_pn, loss_budget, amp_blocked, amp_unblocked>>

BlockFlight ==
    /\ enc_level = "Handshake" /\ flight_delivered < ServerFlight
    /\ in_flight.Handshake = {} /\ ~AmplificationPermits /\ ~amp_blocked
    /\ amp_blocked' = TRUE
    /\ UNCHANGED <<enc_level, keys_alive, addr_validated, bytes_rx, bytes_tx,
                    in_flight, acked, lost, pto_count, send_stream_state, recv_stream_state,
                    conn_max_data, stream_max_data, key_phase, key_update_in_progress,
                    final_size, observed_end, observed_fin, final_size_error, hybrid,
                    client_initials, flight_delivered, next_pn, loss_budget, amp_unblocked>>

ClientProbe ==
    /\ enc_level = "Handshake" /\ amp_blocked /\ ~AmplificationPermits
    /\ ~ClientNoPtoWhenInflightZero \/ ClientInflight > 0
    /\ in_flight.Handshake = {}
    /\ bytes_rx' = bytes_rx + Datagram
    /\ pto_count' = pto_count + 1
    /\ amp_unblocked' = (bytes_tx + Datagram <= 3 * bytes_rx')
    /\ UNCHANGED <<enc_level, keys_alive, addr_validated, bytes_tx,
                    in_flight, acked, lost, send_stream_state, recv_stream_state,
                    conn_max_data, stream_max_data, key_phase, key_update_in_progress,
                    final_size, observed_end, observed_fin, final_size_error, hybrid,
                    client_initials, flight_delivered, next_pn, loss_budget, amp_blocked>>

Drop(space) ==
    /\ (HandshakeActive \/ Confirmed) /\ loss_budget > 0 /\ in_flight[space] # {}
    /\ loss_budget' = loss_budget - 1
    /\ lost' = [lost EXCEPT ![space] = @ \cup in_flight[space]]
    /\ in_flight' = [in_flight EXCEPT ![space] = {}]
    /\ pto_count' = pto_count + 1
    /\ UNCHANGED <<enc_level, keys_alive, addr_validated, bytes_rx, bytes_tx,
                    acked, send_stream_state, recv_stream_state, conn_max_data,
                    stream_max_data, key_phase, key_update_in_progress,
                    final_size, observed_end, observed_fin, final_size_error, hybrid,
                    client_initials, flight_delivered, next_pn, amp_blocked, amp_unblocked>>

ValidateHandshake ==
    /\ enc_level = "Handshake" /\ flight_delivered = ServerFlight
    /\ enc_level' = "OneRtt" /\ addr_validated' = TRUE
    /\ keys_alive' = (keys_alive \ {"Initial"}) \cup {"OneRttGen0"}
    /\ UNCHANGED <<bytes_rx, bytes_tx, in_flight, acked, lost, pto_count,
                    send_stream_state, recv_stream_state, conn_max_data, stream_max_data,
                    key_phase, key_update_in_progress, final_size, observed_end, observed_fin,
                    final_size_error, hybrid, client_initials, flight_delivered,
                    next_pn, loss_budget, amp_blocked, amp_unblocked>>

Confirm ==
    /\ enc_level = "OneRtt"
    /\ enc_level' = "Confirmed"
    /\ keys_alive' = keys_alive \ {"Handshake"}
    /\ UNCHANGED <<addr_validated, bytes_rx, bytes_tx, in_flight, acked, lost, pto_count,
                    send_stream_state, recv_stream_state, conn_max_data, stream_max_data,
                    key_phase, key_update_in_progress, final_size, observed_end, observed_fin,
                    final_size_error, hybrid, client_initials, flight_delivered,
                    next_pn, loss_budget, amp_blocked, amp_unblocked>>

StartKeyUpdate ==
    /\ (Confirmed \/ (EarlyKeyUpdate /\ HandshakeActive))
    /\ key_phase = 0 /\ ~key_update_in_progress
    /\ key_phase' = 1 /\ key_update_in_progress' = TRUE
    /\ keys_alive' = keys_alive \cup {"OneRttGen1"}
    /\ UNCHANGED <<enc_level, addr_validated, bytes_rx, bytes_tx, in_flight,
                    acked, lost, pto_count, send_stream_state, recv_stream_state,
                    conn_max_data, stream_max_data, final_size, observed_end, observed_fin,
                    final_size_error, hybrid, client_initials, flight_delivered,
                    next_pn, loss_budget, amp_blocked, amp_unblocked>>

AckKeyUpdate ==
    /\ Confirmed /\ key_update_in_progress
    /\ key_update_in_progress' = FALSE
    /\ keys_alive' = keys_alive \ {"OneRttGen0"}
    /\ UNCHANGED <<enc_level, addr_validated, bytes_rx, bytes_tx, in_flight,
                    acked, lost, pto_count, send_stream_state, recv_stream_state,
                    conn_max_data, stream_max_data, key_phase, final_size, observed_end, observed_fin,
                    final_size_error, hybrid, client_initials, flight_delivered,
                    next_pn, loss_budget, amp_blocked, amp_unblocked>>

StartStream ==
    /\ Confirmed /\ send_stream_state = "Ready"
    /\ send_stream_state' = "Send"
    /\ UNCHANGED <<enc_level, keys_alive, addr_validated, bytes_rx, bytes_tx,
                    in_flight, acked, lost, pto_count, recv_stream_state,
                    conn_max_data, stream_max_data, key_phase, key_update_in_progress,
                    final_size, observed_end, observed_fin, final_size_error, hybrid, client_initials,
                    flight_delivered, next_pn, loss_budget, amp_blocked, amp_unblocked>>

SendStream ==
    /\ Confirmed /\ send_stream_state \in {"Send", "DataSent"}
    /\ recv_stream_state \in {"Recv", "SizeKnown"} /\ in_flight.Application = {}
    /\ Window <= conn_max_data /\ Window <= stream_max_data
    /\ send_stream_state' = "DataSent"
    /\ in_flight' = [in_flight EXCEPT !.Application = {next_pn}]
    /\ next_pn' = next_pn + 1
    /\ UNCHANGED <<enc_level, keys_alive, addr_validated, bytes_rx, bytes_tx,
                    acked, lost, pto_count, recv_stream_state,
                    conn_max_data, stream_max_data, key_phase, key_update_in_progress,
                    final_size, observed_end, observed_fin, final_size_error, hybrid, client_initials,
                    flight_delivered, loss_budget, amp_blocked, amp_unblocked>>

DeliverStream ==
    /\ Confirmed /\ in_flight.Application # {} /\ recv_stream_state = "Recv"
    /\ recv_stream_state' = "SizeKnown" /\ final_size' = Window
    /\ UNCHANGED <<enc_level, keys_alive, addr_validated, bytes_rx, bytes_tx,
                    in_flight, acked, lost, pto_count, send_stream_state,
                    conn_max_data, stream_max_data, key_phase, key_update_in_progress,
                    observed_end, observed_fin, final_size_error, hybrid, client_initials,
                    flight_delivered, next_pn, loss_budget, amp_blocked, amp_unblocked>>

CompleteStream ==
    /\ Confirmed /\ recv_stream_state = "SizeKnown" /\ in_flight.Application # {}
    /\ send_stream_state' = "DataRecvd" /\ recv_stream_state' = "DataRecvd"
    /\ observed_end' = final_size /\ observed_fin' = TRUE
    /\ in_flight' = [in_flight EXCEPT !.Application = {}]
    /\ acked' = [acked EXCEPT !.Application = @ \cup in_flight.Application]
    /\ UNCHANGED <<enc_level, keys_alive, addr_validated, bytes_rx, bytes_tx,
                    lost, pto_count, conn_max_data, stream_max_data,
                    key_phase, key_update_in_progress, final_size, final_size_error,
                    hybrid, client_initials, flight_delivered, next_pn, loss_budget,
                    amp_blocked, amp_unblocked>>

ReadStream ==
    /\ Confirmed /\ recv_stream_state = "DataRecvd"
    /\ recv_stream_state' = "DataRead"
    /\ conn_max_data' = conn_max_data + observed_end
    /\ stream_max_data' = stream_max_data + observed_end
    /\ UNCHANGED <<enc_level, keys_alive, addr_validated, bytes_rx, bytes_tx,
                    in_flight, acked, lost, pto_count, send_stream_state,
                    key_phase, key_update_in_progress, final_size, observed_end, observed_fin,
                    final_size_error, hybrid, client_initials, flight_delivered,
                    next_pn, loss_budget, amp_blocked, amp_unblocked>>

ResetStream ==
    /\ Confirmed /\ send_stream_state \in {"Send", "DataSent"}
    /\ send_stream_state' = "ResetRecvd" /\ recv_stream_state' = "ResetRecvd"
    /\ final_size' = Window
    /\ in_flight' = [in_flight EXCEPT !.Application = {}]
    /\ UNCHANGED <<enc_level, keys_alive, addr_validated, bytes_rx, bytes_tx,
                    acked, lost, pto_count, conn_max_data, stream_max_data,
                    key_phase, key_update_in_progress, observed_end, observed_fin, final_size_error,
                    hybrid, client_initials, flight_delivered, next_pn, loss_budget,
                    amp_blocked, amp_unblocked>>

ContradictFinalSize ==
    /\ Confirmed /\ final_size >= 0 /\ ~final_size_error
    /\ \E end \in 0..(Window + 1), fin \in BOOLEAN:
        /\ (end > final_size \/ (fin /\ end # final_size))
        /\ observed_end' = end /\ observed_fin' = fin
    /\ final_size_error' = TRUE /\ enc_level' = "Closing"
    /\ send_stream_state' = "ResetRecvd" /\ recv_stream_state' = "ResetRecvd"
    /\ UNCHANGED <<keys_alive, addr_validated, bytes_rx, bytes_tx, in_flight,
                    acked, lost, pto_count, conn_max_data, stream_max_data,
                    key_phase, key_update_in_progress, final_size,
                    hybrid, client_initials, flight_delivered, next_pn, loss_budget,
                    amp_blocked, amp_unblocked>>

Drain ==
    /\ enc_level = "Closing"
    /\ enc_level' = "Draining"
    /\ UNCHANGED <<keys_alive, addr_validated, bytes_rx, bytes_tx, in_flight,
                    acked, lost, pto_count, send_stream_state, recv_stream_state,
                    conn_max_data, stream_max_data, key_phase, key_update_in_progress,
                    final_size, observed_end, observed_fin, final_size_error, hybrid, client_initials,
                    flight_delivered, next_pn, loss_budget, amp_blocked, amp_unblocked>>

Close ==
    /\ enc_level = "Draining"
    /\ enc_level' = "Closed" /\ keys_alive' = {} /\ key_update_in_progress' = FALSE
    /\ UNCHANGED <<addr_validated, bytes_rx, bytes_tx, in_flight, acked, lost, pto_count,
                    send_stream_state, recv_stream_state, conn_max_data, stream_max_data,
                    key_phase, final_size, observed_end, observed_fin, final_size_error,
                    hybrid, client_initials, flight_delivered, next_pn, loss_budget,
                    amp_blocked, amp_unblocked>>

Next ==
    \/ SendInitial \/ DeliverInitial \/ StartFlight \/ SendFlight(FALSE) \/ SendFlight(TRUE) \/ DeliverFlight
    \/ BlockFlight \/ ClientProbe \/ ValidateHandshake \/ Confirm
    \/ \E s \in Spaces: Drop(s)
    \/ StartKeyUpdate \/ AckKeyUpdate
    \/ StartStream \/ SendStream \/ DeliverStream \/ CompleteStream \/ ReadStream \/ ResetStream
    \/ ContradictFinalSize \/ Drain \/ Close

Spec ==
    /\ Init /\ [][Next]_vars
    /\ WF_vars(SendInitial) /\ WF_vars(DeliverInitial) /\ WF_vars(StartFlight)
    /\ WF_vars(SendFlight(FALSE)) /\ WF_vars(DeliverFlight) /\ WF_vars(BlockFlight)
    /\ WF_vars(ClientProbe) /\ WF_vars(ValidateHandshake) /\ WF_vars(Confirm)
    /\ WF_vars(SendStream) /\ WF_vars(DeliverStream) /\ WF_vars(CompleteStream)
    /\ WF_vars(Drain) /\ WF_vars(Close)

TypeOK ==
    /\ enc_level \in {"Initial", "Handshake", "OneRtt", "Confirmed", "Closing", "Draining", "Closed"}
    /\ keys_alive \subseteq {"Initial", "Handshake", "OneRttGen0", "OneRttGen1"}
    /\ addr_validated \in BOOLEAN /\ bytes_rx \in 0..(3 * Datagram) /\ bytes_tx \in 0..(8 * Datagram)
    /\ in_flight \in [Spaces -> SUBSET PacketNumbers]
    /\ acked \in [Spaces -> SUBSET PacketNumbers]
    /\ lost \in [Spaces -> SUBSET PacketNumbers]
    /\ \A s \in Spaces: in_flight[s] \cap (acked[s] \cup lost[s]) = {} /\ acked[s] \cap lost[s] = {}
    /\ pto_count \in 0..2
    /\ send_stream_state \in {"Ready", "Send", "DataSent", "DataRecvd", "ResetSent", "ResetRecvd"}
    /\ recv_stream_state \in {"Recv", "SizeKnown", "DataRecvd", "DataRead", "ResetRecvd", "ResetRead"}
    /\ conn_max_data \in Window..(2 * Window) /\ stream_max_data \in Window..(2 * Window)
    /\ key_phase \in 0..1 /\ key_update_in_progress \in BOOLEAN
    /\ final_size \in {-1, Window} /\ observed_end \in 0..(Window + 1)
    /\ observed_fin \in BOOLEAN /\ final_size_error \in BOOLEAN
    /\ hybrid \in BOOLEAN /\ client_initials \in 0..ClientFlight /\ flight_delivered \in 0..ServerFlight
    /\ next_pn \in PacketNumbers /\ loss_budget \in 0..1
    /\ amp_blocked \in BOOLEAN /\ amp_unblocked \in BOOLEAN

AntiAmplificationInvariant == ~addr_validated => bytes_tx <= 3 * bytes_rx

EncryptionLevelMonotonicity ==
    /\ enc_level \notin {"Initial", "Handshake"} => "Initial" \notin keys_alive
    /\ ~HandshakeActive => "Handshake" \notin keys_alive

KeyUpdateSafety ==
    /\ key_phase > 0 => ~HandshakeActive
    /\ key_update_in_progress => key_phase = 1 /\ {"OneRttGen0", "OneRttGen1"} \subseteq keys_alive

StreamFinalSizeConsistency ==
    /\ (final_size >= 0 /\ (observed_end > final_size \/ (observed_fin /\ observed_end # final_size))) => final_size_error
    /\ final_size_error => enc_level \in {"Closing", "Draining", "Closed"}

LossRecoveryLiveness ==
    /\ HandshakeActive ~> (Confirmed \/ enc_level = "Closed")
    /\ (send_stream_state \in {"Send", "DataSent"}) ~> (send_stream_state \in {"DataRecvd", "ResetRecvd"})

NotReachedPqcMultiPacketConfirmed == ~(hybrid /\ client_initials = 2 /\ Confirmed)
NotReachedKeyUpdateGen1 == key_phase = 0
NotReachedAntiAmpBlockedThenUnblocked == ~amp_unblocked

====
