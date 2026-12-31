#ifndef MARKDOWNRENDERER_H
#define MARKDOWNRENDERER_H

#include <QString>
#include <QTextDocument>
#include <QTextEdit>

namespace Markdown {

// Convert markdown-ish text to HTML for rich display
QString renderToHtml(const QString& text);

// Render into a QTextEdit with proper formatting
void renderInto(QTextEdit* edit, const QString& text);

// Highlight mentions (@username), hashtags (#channel), links
QString highlightSpecial(const QString& text);

// Truncate text for previews
QString truncate(const QString& text, int maxLength);

// Parse emoji shortcodes like :smile: to unicode
QString parseEmojiShortcodes(const QString& text);

} // namespace Markdown

#endif // MARKDOWNRENDERER_H