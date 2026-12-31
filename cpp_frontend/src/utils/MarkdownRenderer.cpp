#include "MarkdownRenderer.h"
#include <QRegularExpression>
#include <QTextCursor>
#include <QTextDocument>

namespace Markdown {

namespace {

// Linkify bare http(s) URLs only in plain text, never inside an anchor we just
// generated (which would otherwise produce nested/broken markup).
QString linkifySegment(const QString& segment)
{
    static const QRegularExpression bare(
        "https?://[^\\s<>\"']+", QRegularExpression::CaseInsensitiveOption);
    static const QString trailing = QStringLiteral(".,;:!?)]}");
    QString out;
    out.reserve(segment.size());
    int last = 0;
    auto it = bare.globalMatch(segment);
    while (it.hasNext()) {
        const QRegularExpressionMatch m = it.next();
        QString url = m.captured(0);
        int keep = url.size();
        while (keep > 0 && trailing.contains(url.at(keep - 1))) --keep;
        if (keep == 0) continue;
        const QString tail = url.mid(keep);
        url.truncate(keep);
        out += segment.mid(last, m.capturedStart() - last);
        out += QStringLiteral("<a href=\"%1\" style=\"color:#00a8fc;text-decoration:none;\">%2</a>%3")
                   .arg(url, url, tail);
        last = m.capturedEnd();
    }
    out += segment.mid(last);
    return out;
}

QString autoLinkBareUrls(const QString& html)
{
    QString out;
    out.reserve(html.size() + 32);
    int pos = 0;
    while (pos < html.size()) {
        const int lt = html.indexOf('<', pos);
        if (lt < 0) {
            out += linkifySegment(html.mid(pos));
            break;
        }
        out += linkifySegment(html.mid(pos, lt - pos));
        if (html.mid(lt, 3).compare(QStringLiteral("<a "), Qt::CaseInsensitive) == 0) {
            const int close = html.indexOf(QStringLiteral("</a>"), lt, Qt::CaseInsensitive);
            if (close >= 0) {
                out += html.mid(lt, close + 4 - lt);
                pos = close + 4;
                continue;
            }
        }
        const int gt = html.indexOf('>', lt);
        if (gt < 0) {
            out += html.mid(lt);
            break;
        }
        out += html.mid(lt, gt + 1 - lt);
        pos = gt + 1;
    }
    return out;
}

} // namespace

QString renderToHtml(const QString& text)
{
    QString html = text.toHtmlEscaped();

    // Code blocks ```...```
    html.replace(QRegularExpression("```([^```]+)```", QRegularExpression::CaseInsensitiveOption),
                 "<pre style=\"background:#1e1f22;padding:8px;border-radius:6px;font-family:Consolas,monospace;color:#dbdee1;\">\\1</pre>");

    // Inline code `...`
    html.replace(QRegularExpression("`([^`]+)`"),
                 "<code style=\"background:#1e1f22;padding:2px 4px;border-radius:4px;font-family:Consolas,monospace;color:#f38ba8;\">\\1</code>");

    // Bold **...**
    html.replace(QRegularExpression("\\*\\*([^*]+)\\*\\*"), "<b>\\1</b>");

    // Italic *...* or _..._
    html.replace(QRegularExpression("(?<!\\*)\\*([^*]+)\\*(?!\\*)"), "<i>\\1</i>");
    html.replace(QRegularExpression("(?<!_)_([^_]+)_(?!_)"), "<i>\\1</i>");

    // Strikethrough ~~...~~
    html.replace(QRegularExpression("~~([^~]+)~~"), "<s>\\1</s>");

    // Underline __...__
    html.replace(QRegularExpression("__([^_]+)__"), "<u>\\1</u>");

    // Headers # ## ###
    html.replace(QRegularExpression("^### (.+)$", QRegularExpression::MultilineOption),
                 "<h3 style=\"color:#ffffff;font-size:16px;\">\\1</h3>");
    html.replace(QRegularExpression("^## (.+)$", QRegularExpression::MultilineOption),
                 "<h2 style=\"color:#ffffff;font-size:18px;\">\\1</h2>");
    html.replace(QRegularExpression("^# (.+)$", QRegularExpression::MultilineOption),
                 "<h1 style=\"color:#ffffff;font-size:22px;\">\\1</h1>");

    // Blockquote > ...
    html.replace(QRegularExpression("^&gt; (.+)$", QRegularExpression::MultilineOption),
                 "<blockquote style=\"border-left:3px solid #5865f2;padding-left:8px;color:#b5bac1;margin:4px 0;\">\\1</blockquote>");

    // Links [text](url): only explicit http(s) URLs become clickable anchors.
    // The input is already HTML-escaped, so scheme checks happen on escaped
    // text; disallowed schemes stay as inert plain text.
    {
        static const QRegularExpression mdLink("\\[([^\\]]+)\\]\\(([^)]+)\\)");
        static const QRegularExpression safeWebUrl(
            "^https?://[^\\s\\x00-\\x1f\\x7f]+$", QRegularExpression::CaseInsensitiveOption);
        QString out;
        out.reserve(html.size());
        int last = 0;
        auto it = mdLink.globalMatch(html);
        while (it.hasNext()) {
            const QRegularExpressionMatch m = it.next();
            out += html.mid(last, m.capturedStart() - last);
            const QString label = m.captured(1);
            const QString url = m.captured(2).trimmed();
            if (safeWebUrl.match(url).hasMatch()) {
                out += QStringLiteral("<a href=\"%1\" style=\"color:#00a8fc;text-decoration:none;\">%2</a>")
                           .arg(url, label);
            } else {
                out += label + QStringLiteral(" (") + url + QStringLiteral(")");
            }
            last = m.capturedEnd();
        }
        out += html.mid(last);
        html = out;
    }

    // Auto-link bare URLs (skips anchors generated above)
    html = autoLinkBareUrls(html);

    // Mentions @username
    html.replace(QRegularExpression("@([a-zA-Z0-9_\\.]+)"),
                 "<span style=\"background:rgba(88,101,242,0.3);color:#c9cdfb;border-radius:3px;padding:0 2px;font-weight:500;\">@\\1</span>");

    // Channel references #channel-name
    html.replace(QRegularExpression("#([a-zA-Z0-9_\\-]+)"),
                 "<span style=\"background:rgba(88,101,242,0.15);color:#5865f2;border-radius:3px;padding:0 2px;\">#\\1</span>");

    // Newlines
    html.replace("\n", "<br/>");

    return html;
}

void renderInto(QTextEdit* edit, const QString& text)
{
    edit->setHtml(renderToHtml(text));
}

QString highlightSpecial(const QString& text)
{
    return renderToHtml(text);
}

QString truncate(const QString& text, int maxLength)
{
    if (text.length() <= maxLength) return text;
    return text.left(maxLength - 3) + "...";
}

QString parseEmojiShortcodes(const QString& text)
{
    static QMap<QString, QString> codes = {
        {":smile:", "😄"}, {":laughing:", "😆"}, {":joy:", "😂"},
        {":wink:", "😉"}, {":heart:", "❤️"}, {":fire:", "🔥"},
        {":thumbsup:", "👍"}, {":thumbsdown:", "👎"}, {":clap:", "👏"},
        {":wave:", "👋"}, {":eyes:", "👀"}, {":100:", "💯"},
        {":check:", "✅"}, {":x:", "❌"}, {":star:", "⭐"},
        {":rocket:", "🚀"}, {":tada:", "🎉"}, {":thinking:", "🤔"},
        {":sob:", "😢"}, {":rage:", "😡"}, {":skull:", "💀"},
    };

    QString result = text;
    for (auto it = codes.begin(); it != codes.end(); ++it) {
        result.replace(it.key(), it.value());
    }
    return result;
}

} // namespace Markdown