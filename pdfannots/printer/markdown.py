from collections import defaultdict
import logging
import textwrap
import typing as typ

from . import Printer
from ..types import RGB, AnnotationType, Pos, Annotation, Document

logger = logging.getLogger('pdfannots')

MAX_CONTEXT_WORDS = 10
"""Maximum number of words returned by trim_context."""

FALLBACK_CONTEXT_WORDS = 4
"""Number of words returned by trim_context in fallback mode."""

CONTEXT_BOUNDARIES = [
    # (separator, keep_on_left, keep_on_right)
    ('. ', False, True),  # sentence boundary
    ('! ', False, True),
    ('? ', False, True),
    (': ', False, False),
    ('; ', False, False),
    ('" ', False, True),   # end of quote
    (' "', True, False),   # start of quote
    (') ', False, True),   # end of parenthesis
    (' (', True, False),   # start of parenthesis
    ('—', False, False),   # em dash
]
"""Rough approximation of natural boundaries in writing, used when searching for context."""


def trim_context(context: str, keep_right: bool) -> str:
    """
    Trim context for presentation.

    Given a potentially-long string of context preceding or following an annotation, identify
    a natural boundary at which to trim it, and return the trimmed string.

    Arguments:
        context     String of captured context
        keep_right  Whether to retain text on the right (True) or left (False) end of the string
    """
    best = None

    for (sep, keep_sep_left, keep_sep_right) in CONTEXT_BOUNDARIES:
        # search for the separator
        i = context.rfind(sep) if keep_right else context.find(sep)
        if i < 0:
            continue

        # include the separator if desired
        if (keep_right and not keep_sep_left) or (not keep_right and keep_sep_right):
            i += len(sep)

        # extract the candidate string
        candidate = context[i:] if keep_right else context[:i]

        if best is None or len(candidate) < len(best):
            best = candidate
            if len(candidate.split()) <= 1:
                break

    if best is not None and len(best.split()) <= MAX_CONTEXT_WORDS:
        return best

    # Give up and take a few words, whatever they are.
    if keep_right:
        fallback = '...' + ' '.join(context.split()[-FALLBACK_CONTEXT_WORDS:])
        if context[-1].isspace():
            fallback += context[-1]
    else:
        fallback = ' '.join(context.split()[:FALLBACK_CONTEXT_WORDS]) + '...'
        if context[0].isspace():
            fallback = context[0] + fallback

    return fallback


class MarkdownPrinter(Printer):
    BULLET_INDENT1 = " * "
    BULLET_INDENT2 = "   "
    QUOTE_INDENT = BULLET_INDENT2 + "> "

    def __init__(
        self,
        *,
        condense: bool = True,                  # Permit use of the condensed format
        page_number_offset: int = 0,            # Page number offset
        print_author: bool = False,             # Whether to print annotation authors
        print_filename: bool = False,           # Whether to print file names
        remove_hyphens: bool = True,            # Whether to remove hyphens across a line break
        use_page_labels: bool = True,           # Whether to use page labels
        wrap_column: typ.Optional[int] = None,  # Column at which output is word-wrapped
        **kwargs: typ.Any                       # Other args, ignored
    ) -> None:
        self.page_number_offset = page_number_offset
        self.print_author = print_author
        self.print_filename = print_filename
        self.remove_hyphens = remove_hyphens
        self.use_page_labels = use_page_labels
        self.wrap_column = wrap_column
        self.condense = condense

        if self.wrap_column:
            # For bullets, we need two text wrappers: one for the leading
            # bullet on the first paragraph, one without.
            self.bullet_tw1 = textwrap.TextWrapper(
                width=self.wrap_column,
                initial_indent=self.BULLET_INDENT1,
                subsequent_indent=self.BULLET_INDENT2)

            self.bullet_tw2 = textwrap.TextWrapper(
                width=self.wrap_column,
                initial_indent=self.BULLET_INDENT2,
                subsequent_indent=self.BULLET_INDENT2)

            # For blockquotes, each line is prefixed with "> "
            self.quote_tw = textwrap.TextWrapper(
                width=self.wrap_column,
                initial_indent=self.QUOTE_INDENT,
                subsequent_indent=self.QUOTE_INDENT)

    def print_file(
        self,
        filename: str,
        document: Document
    ) -> typ.Iterator[str]:
        body_iter = self.emit_body(document)

        if self.print_filename:
            # Print the file name, only if there is some output.
            try:
                first = next(body_iter)
            except StopIteration:
                pass
            else:
                yield "# File: '%s'\n\n" % filename
                yield first

        yield from body_iter

    @staticmethod
    def format_pos(
        pos: Pos,
        document: Document,
        use_page_label: bool,
        page_number_offset: int,
        author: typ.Optional[str] = None
    ) -> str:

        result = pos.page.format_name(
            use_label=use_page_label,
            page_number_offset=page_number_offset).title()

        if author:
            result += " [%s]" % author

        o = document.nearest_outline(pos)
        if o:
            result += " (%s)" % o.title

        return result

    def format_label(
        self,
        pos: Pos,
        document: Document,
        author: typ.Optional[str],
        extra: typ.Optional[str]
    ) -> str:
        """
        Format the label that introduces an annotation, e.g. "Page #2 (Section) Highlight:".

        This is called only for annotations that will actually be printed.
        """
        return self.format_pos(
            pos, document, self.use_page_labels, self.page_number_offset,
            author=author,
        ) + (" " + extra if extra else "") + ":"

    def format_bullet(
        self,
        paras: typ.List[str],
        quote: typ.Optional[typ.Tuple[int, int]] = None
    ) -> str:
        """
        Format a Markdown bullet, wrapped as desired.
        """

        if quote is not None:
            (quotepos, quotelen) = quote
            assert quotepos > 0  # first paragraph to format as a block-quote
            assert quotelen > 0  # length of the blockquote in paragraphs
            assert quotepos + quotelen <= len(paras)

        # emit the first paragraph with the bullet
        if self.wrap_column:
            ret = self.bullet_tw1.fill(paras[0])
        else:
            ret = self.BULLET_INDENT1 + paras[0]

        # emit subsequent paragraphs
        npara = 1
        for para in paras[1:]:
            # are we in a blockquote?
            inquote = quote and npara >= quotepos and npara < quotepos + quotelen

            # emit a paragraph break
            # if we're going straight to a quote, we don't need an extra newline
            ret = ret + ('\n' if quote and npara == quotepos else '\n\n')

            if self.wrap_column:
                tw = self.quote_tw if inquote else self.bullet_tw2
                ret = ret + tw.fill(para)
            else:
                indent = self.QUOTE_INDENT if inquote else self.BULLET_INDENT2
                ret = ret + indent + para

            npara += 1

        return ret

    def merge_context(self, annot: Annotation, text: str) -> str:
        """Merge the context for a strikeout or caret annotation into the text."""
        (pre, post) = annot.get_context(self.remove_hyphens)

        if pre:
            pre = trim_context(pre, keep_right=True)

        if post:
            post = trim_context(post, keep_right=False)

        if annot.subtype == AnnotationType.StrikeOut:
            return pre + '~~' + text + '~~' + post
        else:
            assert annot.subtype == AnnotationType.Caret
            if text.isspace():
                return pre.rstrip(' ') + ' ^ ' + post.lstrip(' ')
            elif len(text) > 2:
                # sometimes inserting between two words results in text being like "x x"
                text_split = text.split(None, 1)
                return pre + text_split[0] + ' ^ ' + ''.join(text_split[1:]) + post
            elif len(text) == 2:
                # insert between two characters
                return pre + text[0] + '^' + text[1] + post
            elif not pre or pre[-1].isspace():
                # insert at the beginning of a paragraph or before a word
                return pre + '^ ' + text + post
            elif not post or post[0].isspace():
                # insert at the end of a paragraph or after a word
                return pre + text + ' ^' + post
            else:
                # seems to only occur when inserting at the begining of a line (not paragraph)
                return pre + ' ^ ' + text + post

    def format_annot(
        self,
        annot: Annotation,
        document: Document,
        extra: typ.Optional[str] = None
    ) -> str:
        # Capture the author before a Caret may be swapped for its StrikeOut child.
        author = annot.author if self.print_author else None

        # Limited support for Caret annotations with a single "reply" of type StrikeOut
        contents = annot.contents
        if annot.subtype == AnnotationType.Caret and annot.group_children:
            child = annot.get_child_by_type(AnnotationType.StrikeOut)
            if child:
                annot = child
                if child.contents:
                    logger.warning("Ignored StrikeOut comment: %s", child.contents)

        # capture item text and contents (i.e. the comment), and split the latter into paragraphs
        text = annot.gettext(self.remove_hyphens) or ''
        comment = [l for l in contents.splitlines() if l] if contents else []

        if annot.has_context():
            text = self.merge_context(annot, text)

        # we are either printing: item text and item contents, or one of the two
        # if we see an annotation with neither, something has gone wrong
        if not (text or comment):
            logger.warning('%s annotation at %s has neither text nor a comment; skipped',
                           annot.subtype.name, annot.pos)
            return ''

        assert annot.pos is not None
        label = self.format_label(annot.pos, document, author, extra)

        # If we have short (few words) text with a short or no comment, and the
        # text contains no embedded full stops or quotes, then we'll just put
        # quotation marks around the text and merge the two into a single paragraph.
        if (self.condense
            and text
            and not annot.has_context()
            and len(text.split()) <= 10  # words
            and all([x not in text for x in ['"', '. ']])
                and (not comment or len(comment) == 1)):
            msg = label + ' "' + text + '"'
            if comment:
                msg = msg + ' -- ' + comment[0]
            return self.format_bullet([msg]) + "\n\n"

        # If there is no text and a single-paragraph comment, it also goes on
        # one line.
        elif comment and not text and len(comment) == 1:
            msg = label + " " + comment[0]
            return self.format_bullet([msg]) + "\n\n"

        # Otherwise, text (if any) turns into a blockquote, and the comment (if
        # any) into subsequent paragraphs.
        else:
            msgparas = [label] + [text] + comment
            quotepos = (1, 1) if text else None
            return self.format_bullet(msgparas, quotepos) + "\n\n"

    def emit_body(
        self,
        document: Document
    ) -> typ.Iterator[str]:
        for a in document.iter_annots():
            yield self.format_annot(a, document, a.subtype.name)


class GroupedMarkdownPrinter(MarkdownPrinter):
    ANNOT_NITS = frozenset({AnnotationType.Caret, AnnotationType.Squiggly,
                            AnnotationType.StrikeOut, AnnotationType.Underline})
    ALL_SECTIONS = ["highlights", "comments", "nits"]

    def __init__(
        self,
        *,
        sections: typ.Sequence[str] = ALL_SECTIONS,  # controls the order of sections output
        group_by_color: bool = False,                # Whether to group by color
        **kwargs: typ.Any                            # other args -- see superclass
    ) -> None:
        super().__init__(**kwargs)
        self.sections = sections
        self.group_by_color = group_by_color
        self._fmt_header_called: bool

    def emit_body(
        self,
        document: Document
    ) -> typ.Iterator[str]:

        self._fmt_header_called = False

        def fmt_header(name: str, level: int = 2) -> str:
            """
            A function that formats a header with a given name and level.

            Parameters:
                name (str): The name of the header.
                level (int, optional): The level of the header. Defaults to 2.

            Returns:
                str: The formatted header.
            """
            # emit blank separator line if needed
            prefix = '\n' if self._fmt_header_called else ''
            self._fmt_header_called = True
            header = '#' * level
            return prefix + header + " " + name + "\n"

        # Partition annotations into nits, comments, and highlights.
        nits: typ.List[Annotation] = []
        highlights: typ.List[Annotation] = []  # When grouping by color holds only undefined annots
        highlights_by_color: typ.DefaultDict[RGB, typ.List[Annotation]] = defaultdict(list)
        comments: typ.List[Annotation] = []
        comments_by_color: typ.DefaultDict[RGB, typ.List[Annotation]] = defaultdict(list)
        for a in document.iter_annots():
            if a.subtype in self.ANNOT_NITS:
                nits.append(a)
            elif a.contents:
                if self.group_by_color and a.color:
                    comments_by_color[a.color].append(a)
                else:
                    comments.append(a)
            elif a.subtype == AnnotationType.Highlight:
                if self.group_by_color and a.color:
                    highlights_by_color[a.color].append(a)
                else:
                    highlights.append(a)

        for secname in self.sections:
            if (highlights or highlights_by_color) and secname == 'highlights':
                yield fmt_header("Highlights")

                for color, annots in highlights_by_color.items():
                    yield fmt_header(f"Color: {color.ashex()}", level=3)
                    for a in annots:
                        yield self.format_annot(a, document)

                if highlights and self.group_by_color:
                    yield fmt_header("Color: undefined", level=3)

                for a in highlights:
                    yield self.format_annot(a, document)

            if (comments or comments_by_color) and secname == 'comments':
                yield fmt_header("Detailed comments")

                for color, annots in comments_by_color.items():
                    yield fmt_header(f"Color: {color.ashex()}", level=3)
                    for a in annots:
                        yield self.format_annot(a, document)

                if comments and self.group_by_color:
                    yield fmt_header("Color: undefined", level=3)

                for a in comments:
                    yield self.format_annot(a, document)

            if nits and secname == 'nits':
                yield fmt_header("Nits")
                for a in nits:
                    extra = None
                    if a.subtype == AnnotationType.Caret:
                        if a.get_child_by_type(AnnotationType.StrikeOut):
                            extra = "suggested replacement"
                        else:
                            extra = "suggested insertion"
                    elif a.subtype == AnnotationType.StrikeOut:
                        extra = "suggested deletion"

                    yield self.format_annot(a, document, extra)


class PageMarkdownPrinter(MarkdownPrinter):
    """
    Markdown printer that emits a page-by-page breakdown of annotations.

    Each page with at least one annotation gets its own heading, followed by that
    page's annotations (of all types) in document order. This is convenient as a
    starting point for replying to each of a reviewer's comments in turn.

    Each annotation is labelled with a number that is unique within the document
    (e.g. "#3 (Section) Highlight:"), so that it can be referred to unambiguously. Numbers run
    continuously across pages. They are identifiers only: the order of annotations
    within a page is a heuristic, and need not match the visual reading order.
    """

    def __init__(self, **kwargs: typ.Any) -> None:
        super().__init__(**kwargs)
        self._annot_count = 0

    def format_label(
        self,
        pos: Pos,
        document: Document,
        author: typ.Optional[str],
        extra: typ.Optional[str]
    ) -> str:
        # The page is given by the enclosing heading, so the label omits it and
        # instead carries the annotation's number, skipped annotations don't consume a number.
        self._annot_count += 1
        result = "#%d" % self._annot_count

        if author:
            result += " [%s]" % author

        o = document.nearest_outline(pos)
        if o:
            result += " (%s)" % o.title

        return result + (" " + extra if extra else "") + ":"

    def emit_body(
        self,
        document: Document
    ) -> typ.Iterator[str]:
        # Numbering restarts for each document
        self._annot_count = 0

        first = True
        for page in document.pages:
            body = []
            for a in page.annots:
                # Same filter as Document.iter_annots(): primary annotations only
                if a.is_group_child or a.in_reply_to:
                    continue
                formatted = self.format_annot(a, document, a.subtype.name)
                if formatted:
                    body.append(formatted)

            if not body:
                continue

            heading = page.format_name(
                use_label=self.use_page_labels,
                page_number_offset=self.page_number_offset).title()
            yield ('' if first else '\n') + '## ' + heading + '\n'
            yield from body
            first = False
