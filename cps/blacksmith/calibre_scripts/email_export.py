# -*- coding: utf-8 -*-

#  This file is part of Calibre-Blacksmith, a fork of Calibre-Web
#  (https://github.com/janeczku/calibre-web)
#
#  This program is free software: you can redistribute it and/or modify
#  it under the terms of the GNU General Public License as published by
#  the Free Software Foundation, either version 3 of the License, or
#  (at your option) any later version.
#
#  This program is distributed in the hope that it will be useful,
#  but WITHOUT ANY WARRANTY; without even the implied warranty of
#  MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
#  GNU General Public License for more details.
#
#  You should have received a copy of the GNU General Public License
#  along with this program. If not, see <http://www.gnu.org/licenses/>.

"""Optional helper run INSIDE calibre (never imported by Calibre-Blacksmith):

    calibre-debug -e email_export.py -- values <library> <book_id> <fmt>
        prints  VALUES:[[dest, value], ...]   (email plugboard evaluated by calibre)

    calibre-debug -e email_export.py -- apply <library> <book_id> <fmt> <file>
        embeds the book's metadata, with the email plugboard applied, into <file> in place

Used only when calibre-debug is available and the built-in evaluator can't
handle a template (template functions, program: mode, custom columns) or the
format isn't EPUB. Kept in its own folder because calibre-debug adds the
script's folder to sys.path.
"""

import json
import sys
import traceback

PLUGBOARD_EMAIL_VALUE = 'email'


def main(argv):
    mode, library_path, book_id, fmt = argv[1], argv[2], int(argv[3]), argv[4].lower()

    from calibre.library import db as open_db
    from calibre.library.save_to_disk import find_plugboard
    from calibre.ebooks.metadata.book.formatter import SafeFormat

    cache = open_db(library_path, read_only=True).new_api
    mi = cache.get_metadata(book_id, get_cover=(mode == 'apply'), cover_as_data=True)
    cpb = find_plugboard(PLUGBOARD_EMAIL_VALUE, fmt, cache.pref('plugboards', {}) or {}) or []

    if mode == 'values':
        formatter = SafeFormat()
        formatter.allow_python_templates = False
        values = [[dest, formatter.safe_format(src, mi, 'PLUGBOARD TEMPLATE ERROR', mi)] for src, dest in cpb]
        sys.stdout.write('VALUES:' + json.dumps(values) + '\n')
        return 0

    if mode == 'apply':
        from calibre.ebooks.metadata.meta import set_metadata
        newmi = mi
        if cpb:
            newmi = mi.deepcopy_metadata()
            newmi.template_to_attribute(mi, cpb)
        with open(argv[5], 'r+b') as stream:
            set_metadata(stream, newmi, fmt)
        return 0

    sys.stderr.write('unknown mode %r\n' % mode)
    return 2


if __name__ == '__main__':
    try:
        sys.exit(main(sys.argv))
    except SystemExit:
        raise
    except Exception:
        sys.stderr.write(traceback.format_exc())
        sys.exit(1)
