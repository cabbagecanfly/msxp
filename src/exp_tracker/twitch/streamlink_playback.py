"""Load optional browser authentication without putting credentials in process arguments."""

import re
import sys
from tempfile import NamedTemporaryFile, TemporaryDirectory

from .twitch_auth import AuthError, credentials


def playback_token():
    try:
        value = credentials(keys=('TWITCH_PLAYBACK_TOKEN',))['TWITCH_PLAYBACK_TOKEN']
    except AuthError as error:
        raise ValueError(error.reason) from None
    if value and not re.fullmatch(r'[A-Za-z0-9]+', value):
        raise ValueError('TWITCH_PLAYBACK_TOKEN must contain only the bare alphanumeric browser token')
    return value


def check_first_playable():
    """Streamlink asks Twitch for every quality's playlist (about 6 requests, 0.9 s on the VPS) and plays one.
    Twitch lists the best first: stop asking once one answers. An offline channel still finds none."""
    from streamlink.stream.hls import HLSStream  # The CLI loads its own copy of the Twitch plugin; this base is shared.

    check, playable = HLSStream._check_streams.__func__, False

    def check_until_playable(cls, *args):
        nonlocal playable
        if playable:
            return True, args[-1]
        playable, segment_status = check(cls, *args)
        return playable, segment_status
    HLSStream._check_streams = classmethod(check_until_playable)


def prefer_original():
    """Streamlink ranks qualities by the sum of the numbers in their names, so its 'best' is Twitch's recompressed 720p30
    copy, not a 30 fps streamer's own 720p with twice the bitrate. Copies always name their frame rate: a bare name is the original."""
    from streamlink.plugin.plugin import Plugin

    weigh = Plugin.stream_weight.__func__

    def weigh_original(cls, stream):
        weight, group = weigh(cls, stream)
        return weight + 31 * bool(re.fullmatch(r'\d+p', stream)), group  # Just above a 30 fps copy.
    Plugin.stream_weight = classmethod(weigh_original)


def main():
    from streamlink_cli.main import main as streamlink_main

    check_first_playable()
    prefer_original()
    token = playback_token()
    if not token:
        return streamlink_main()
    # Close before Streamlink reopens it on Windows; both directory and file are private.
    with TemporaryDirectory(prefix='msxp-streamlink-') as directory:
        with NamedTemporaryFile(mode='w', encoding='utf-8', dir=directory, delete=False) as config:
            config.write('twitch-api-header=Authorization=OAuth ' + token + '\n')
        original = sys.argv
        try:
            sys.argv = [original[0], '@' + config.name, *original[1:]]
            return streamlink_main()
        finally:
            sys.argv = original


if __name__ == '__main__':
    main()
