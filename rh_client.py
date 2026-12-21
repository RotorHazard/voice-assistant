#!/usr/bin/env python
'''SocketIO client for a running RotorHazard server.

Sends the server's built-in events and waits for the broadcast to come back,
which is how a send is confirmed: 'play_callout_text' and 'broadcast_message'
are rebroadcast to every client, including the sender.
'''

import base64
import ipaddress
import re
import socket
import threading
import time
from urllib.parse import urlsplit, urlunsplit

import socketio

DEFAULT_SERVER = 'http://localhost:5000'
SPEAK_EVENT = 'play_callout_text'
MESSAGE_EVENT = 'broadcast_message'
PAUSE_EVENT = 'pause_speaking_queue'
RESUME_EVENT = 'resume_speaking_queue'
ECHO_EVENT = 'phonetic_text'
MESSAGE_ECHO_EVENT = 'priority_message'
ASK_EVENT = 'get_callout_text'
ASK_REPLY_EVENT = 'callout_text'
LAP_EDITED_EVENT = 'lap_edited'
LAPS_AUTO_ADJUSTED_EVENT = 'laps_auto_adjusted'
RACE_LIST_EVENT = 'race_list'
# events the server sends to this socket in answer to something it was asked;
# anything in this list can be waited for with request(). race_list is also
# broadcast after a save, which is why request() takes only the event it waits for
REPLY_EVENTS = (ASK_REPLY_EVENT, LAP_EDITED_EVENT, LAPS_AUTO_ADJUSTED_EVENT, RACE_LIST_EVENT)

SCHEME_RE = re.compile(r'^[a-zA-Z][a-zA-Z0-9+.\-]*://')


def normalize_url(url):
    """Add the scheme when it was left off, so "192.168.0.99:5000" is enough.

    Tested with a regex rather than urlsplit because a bare "timer:5000" parses
    as scheme "timer" with path "5000", which is not what anyone typing it
    means. Only a real scheme, letter first, counts as one already being there.
    """
    url = url.strip()
    return url if SCHEME_RE.match(url) else 'http://' + url


def resolve_ipv4(url):
    """Pin the server's host to one IPv4 address for the rest of the session.

    A name resolving to both ::1 and 127.0.0.1 -- which "localhost" always does
    -- costs about two seconds on every connection, because the IPv6 candidate
    is tried first and RotorHazard listens on IPv4 only. Asking getaddrinfo for
    AF_INET alone drops that candidate rather than waiting it out, and does so
    for any host form, not just the default.

    Returns (url, note); note is None when nothing was changed. The URL is left
    alone whenever there is nothing to gain or something to lose: a non-http
    scheme, since rewriting the host would break certificate validation, a host
    that is already a literal address, or a name with no IPv4 address at all.
    The address is fixed for the session, so a lease change would strand it.
    """
    parts = urlsplit(url)
    host = parts.hostname
    if parts.scheme != 'http' or not host:
        return url, None
    try:
        ipaddress.ip_address(host)
        return url, None
    except ValueError:
        pass
    try:
        addr = socket.getaddrinfo(
            host, parts.port, socket.AF_INET, socket.SOCK_STREAM)[0][4][0]
    except OSError as ex:
        return url, 'no IPv4 address for {!r} ({}); using it as given'.format(
            host, type(ex).__name__)
    # userinfo is preserved because the guarded events will need HTTP Basic
    userinfo = ''
    if parts.username:
        userinfo = parts.username
        if parts.password:
            userinfo += ':' + parts.password
        userinfo += '@'
    netloc = userinfo + addr
    if parts.port is not None:
        netloc += ':{}'.format(parts.port)
    resolved = urlunsplit((parts.scheme, netloc, parts.path, parts.query, parts.fragment))
    if resolved == url:
        return url, None
    return resolved, '{} resolved to {}'.format(host, addr)


# events RotorHazard pushes constantly; hidden unless --verbose
NOISY_EVENTS = {'heartbeat', 'pi_time', 'node_data', 'cluster_status',
                'environmental_data', 'current_laps', 'leaderboard'}


class Client():
    '''Wraps a SocketIO connection to RotorHazard with round-trip confirmation.'''

    def __init__(self, url, verbose=False, auth=None):
        self.url = url
        self.verbose = verbose
        # RotorHazard guards its SocketIO events with the admin credentials read
        # from request.authorization, so the pair rides on the handshake as an
        # ordinary Basic header. The server caches the result for the life of the
        # connection, so this is sent once rather than per event.
        self.headers = {}
        if auth:
            token = base64.b64encode(
                '{}:{}'.format(auth[0], auth[1]).encode('utf-8')).decode('ascii')
            self.headers['Authorization'] = 'Basic ' + token
        self.auth_name = auth[0] if auth else None
        # Reconnection is on: a timer that goes away mid-race comes back by
        # itself rather than leaving an assistant that still hears commands and
        # can no longer answer any of them. The stored connection headers are
        # replayed on each attempt, so the Basic auth pair survives. Attempts are
        # unlimited and back off to reconnection_delay_max, which matters at a
        # race where the outage may be a router rebooting rather than a moment.
        self.sio = socketio.Client(reconnection=True, reconnection_attempts=0,
                                   reconnection_delay=1, reconnection_delay_max=5)
        # called with True/False as the connection comes and goes
        self.on_connection_change = None
        # called with (event, payload) for every event with no handler of its own
        self.on_event = None
        self._connected_before = False
        # set while disconnecting on purpose, so shutting down does not report
        # itself as an outage and promise a retry that will never come
        self._closing = False
        self.echo = threading.Event()
        self.last_echo = None
        # which event the echo arrived on. A guarded event that RotorHazard
        # refuses is not answered at all: it replies with a priority message
        # instead, so the event an echo came back on is what tells the two apart.
        self.last_echo_event = None
        # answers to request(), which are sent to this socket alone rather than
        # broadcast, so they need a waiter of their own
        self.reply = threading.Event()
        self.last_reply = None
        self.last_reply_event = None
        # the reply event request() is waiting for; any other is ignored
        self.awaited_reply = None
        self.sio.on(ECHO_EVENT, self._on_echo)
        self.sio.on(MESSAGE_ECHO_EVENT, self._on_message_echo)
        for event in REPLY_EVENTS:
            self.sio.on(event, self._reply_handler(event))
        self.sio.on('*', self._on_any)
        self.sio.on('connect', self._on_connect)
        self.sio.on('disconnect', self._on_disconnect)

    def _on_connect(self):
        if self._connected_before:
            print('  ** reconnected to {}'.format(self.url))
        self._connected_before = True
        if self.on_connection_change:
            self.on_connection_change(True)

    def _on_disconnect(self):
        if self._closing:
            return
        print('  ** lost the connection to {}; retrying'.format(self.url))
        if self.on_connection_change:
            self.on_connection_change(False)

    def _on_echo(self, data):
        self.last_echo_event = ECHO_EVENT
        self.last_echo = data.get('text') if isinstance(data, dict) else data
        print('  <- {} {!r}'.format(ECHO_EVENT, self.last_echo))
        self.echo.set()

    def _on_message_echo(self, data):
        self.last_echo_event = MESSAGE_ECHO_EVENT
        self.last_echo = data.get('message') if isinstance(data, dict) else data
        print('  <- {} {!r}'.format(MESSAGE_ECHO_EVENT, self.last_echo))
        self.echo.set()

    def _reply_handler(self, event):
        def on_reply(data):
            if event != self.awaited_reply:
                return
            self.last_reply_event = event
            self.last_reply = data
            print('  <- {} {}'.format(event, str(data)[:160]))
            self.reply.set()
        return on_reply

    def request(self, event, payload, reply_event, timeout):
        """Send one event and wait for the server's reply to this socket.

        Returns the reply's data, or None if nothing came back in time or the
        reply arrived on some other event. Distinct from send(), which waits
        for a broadcast to come back round: these replies go to the asker only.
        A reply event other than reply_event is ignored, so a race_list
        broadcast arriving meanwhile cannot be taken for the answer.
        """
        self.reply.clear()
        self.last_reply = None
        self.last_reply_event = None
        self.awaited_reply = reply_event
        print('  -> {} {}'.format(event, payload))
        try:
            self.sio.emit(event, payload)
        except Exception as ex:
            print('  !! could not send {}: {}'.format(event, ex))
            return None
        if not self.reply.wait(timeout):
            print('  !! no {} within {:.1f}s'.format(reply_event, timeout))
            return None
        return self.last_reply if self.last_reply_event == reply_event else None

    def _on_any(self, event, *args):
        if self.on_event:
            self.on_event(event, args[0] if args else None)
        if event in NOISY_EVENTS and not self.verbose:
            return
        if event in (ECHO_EVENT, MESSAGE_ECHO_EVENT):
            return
        if self.verbose:
            print('  <- {} {}'.format(event, str(args)[:160]))

    def connect(self):
        print('Connecting to {}{}'.format(
            self.url, ' as ' + self.auth_name if self.auth_name else ''))
        self.sio.connect(self.url, headers=self.headers,
                         transports=['websocket', 'polling'])
        print('Connected (sid {})'.format(self.sio.sid))

    def send(self, event, payload, timeout, expect=None):
        '''Emit one event and wait for the server to broadcast it back.

        expect names the event the echo must arrive on. Anything else is not the
        answer that was asked for -- most importantly a priority message, which
        is how a refused guarded event comes back -- so it counts as a failure
        and leaves last_echo_event saying what did arrive.
        '''
        self.echo.clear()
        self.last_echo = None
        self.last_echo_event = None
        print('  -> {} {}'.format(event, payload))
        try:
            self.sio.emit(event, payload)
        except Exception as ex:
            # same reasoning as emit(): a reply that cannot be sent is a failed
            # reply, not a reason to stop listening
            print('  !! could not send {}: {}'.format(event, ex))
            return False
        if not self.echo.wait(timeout):
            print('  !! no echo within {:.1f}s'.format(timeout))
            return False
        return expect is None or self.last_echo_event == expect

    def speak(self, text, timeout, extra=None):
        """Have the server speak one callout, ahead of anything already queued.

        priority puts it at the front of the browser's speak queue. Every callout
        from here is an answer to something the operator just asked while flying,
        so it is worth more than the race commentary it would otherwise queue
        behind -- by the time a backlog of lap callouts had drained, the answer
        would be stale. Older servers read only 'callout' and ignore the flag.
        """
        payload = {'callout': text, 'priority': True}
        if extra:
            # a pilot for the per-pilot substitutions; the server resolves the
            # seat from it, since those are gated on the node rather than the id
            payload.update(extra)
        return self.send(SPEAK_EVENT, payload, timeout, expect=ECHO_EVENT)

    def ask(self, text, timeout, extra=None):
        """Expand a callout and hand back the text instead of speaking it.

        The only way to get a value rather than a sentence. speak() sends the
        expansion straight to the browser, so a callout whose wording has to be
        decided here -- a lap number rather than a lap count -- has to be
        expanded first and spoken afterwards.

        Returns the expanded text, or None if nothing came back. An empty string
        is an answer: it is what the server sends when the token has no data.
        """
        payload = {'callout': text}
        if extra:
            payload.update(extra)
        reply = self.request(ASK_EVENT, payload, ASK_REPLY_EVENT, timeout)
        return reply.get('text') if isinstance(reply, dict) else reply

    def message(self, text, interrupt, timeout):
        return self.send(MESSAGE_EVENT, {'message': text, 'interrupt': interrupt}, timeout,
                         expect=MESSAGE_ECHO_EVENT)

    def emit(self, event, payload=None):
        """Send an event without waiting for anything back. True if it went.

        The speak-queue events answer with neither an echo nor a confirmation --
        the server only rebroadcasts them to the browsers -- so there is nothing
        to wait for and send() would report every one of them as a failure.

        A dropped connection is reported rather than raised. These are
        best-effort notifications sent from inside the audio loop and from the
        shutdown path, and neither is a place where losing the timer should take
        the assistant down or bury the error that caused it.

        No payload means no argument at all, rather than an empty object. The
        server's handlers take the event's own arguments and pass them straight
        on: 'save_laps' reaches a save() that takes none, so an empty object
        sent to be helpful arrives as an argument too many and the save fails
        with a TypeError. 'stop_race' survived the same treatment only because
        an empty dict happens to be falsy in the place its argument lands.
        """
        print('  -> {}'.format(event))
        try:
            if payload is None:
                self.sio.emit(event)
            else:
                self.sio.emit(event, payload)
            return True
        except Exception as ex:
            print('  !! could not send {}: {}'.format(event, ex))
            return False

    @property
    def connected(self):
        return self.sio.connected

    def pause_speaking(self):
        """Hold the browser's speak queue while a reply is being prepared.

        The browser lifts the hold by itself after SPEAK_QUEUE_PAUSE_TIMEOUT_SECS
        (5 at the time of writing) and on any priority callout, so a pause can
        silence race commentary only briefly even if the resume never arrives.

        Returns whether the request went, so a caller can avoid recording a hold
        that was never asked for.
        """
        return self.emit(PAUSE_EVENT)

    def resume_speaking(self):
        return self.emit(RESUME_EVENT)

    def rejected_for_auth(self):
        '''Whether the last send came back as a priority message it did not ask for.

        RotorHazard cannot answer a SocketIO event with an HTTP 401, so a guarded
        event it refuses is simply dropped and a priority message is sent to that
        client alone. Matching on the message text would be matching on a
        translated string, so the event it arrived on is used instead.
        '''
        return self.last_echo_event == MESSAGE_ECHO_EVENT

    def disconnect(self):
        '''Close the connection on purpose. Cancels reconnection.'''
        self._closing = True
        try:
            self.sio.disconnect()
        except Exception:
            pass

class SimClient(Client):
    """A Client that talks to nobody, for running without a timer.

    Subclasses rather than reimplements so it cannot drift out of step with the
    real thing: everything above the wire -- speak(), message(), pause_speaking(),
    resume_speaking() -- is inherited unchanged, and only the four methods that
    actually reach the network are replaced.

    Sends succeed and echo back the text that was sent. That keeps the assistant
    on exactly its normal path, including the mic-mute timing taken from the echo.
    What it cannot simulate is the server's own work: a %TOKEN% comes back as
    itself, because expanding it is the thing the server would have done.
    """

    def connect(self):
        print('Simulation: not connecting to {}'.format(self.url))

    def send(self, event, payload, timeout, expect=None):
        text = payload.get('callout') or payload.get('message') or ''
        print('  ~> {} {!r}'.format(event, text))
        self.last_echo = text
        self.last_echo_event = expect
        return True

    def emit(self, event, payload=None):
        print('  ~> {}'.format(event))
        return True

    def ask(self, text, timeout, extra=None):
        # as with send(), the expansion is the server's work and there is no
        # server; the token comes back as itself
        print('  ~> {} {!r}'.format(ASK_EVENT, text))
        return text

    def request(self, event, payload, reply_event, timeout):
        # nobody is there to reply; the caller treats it as a refusal
        print('  ~> {} {}'.format(event, payload))
        return None

    def disconnect(self):
        pass

    def rejected_for_auth(self):
        return False

