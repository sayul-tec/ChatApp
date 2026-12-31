#include "MessageWidget.h"
#include "../utils/MarkdownRenderer.h"
#include "../utils/AvatarCache.h"
#include "../network/ApiClient.h"
#include <QLabel>
#include <QTextEdit>
#include <QHBoxLayout>
#include <QVBoxLayout>
#include <QMenu>
#include <QContextMenuEvent>
#include <QMouseEvent>
#include <QPixmap>
#include <QPainter>
#include <QPainterPath>
#include <QStyle>
#include <QInputDialog>
#include <QClipboard>
#include <QApplication>
#include <QPushButton>
#include <QDesktopServices>
#include <QUrl>

namespace {

QColor nameColor(const QString& name)
{
    static const QList<QColor> palette = {
        QColor("#7dd3fc"), QColor("#86efac"), QColor("#fca5a5"),
        QColor("#d8b4fe"), QColor("#fde68a"), QColor("#67e8f9"),
        QColor("#a7f3d0"), QColor("#f9a8d4"),
    };
    return palette[qHash(name) % palette.size()];
}

} // namespace

MessageWidget::MessageWidget(const Message& message, QWidget *parent)
    : QWidget(parent), m_message(message)
{
    setObjectName("MessageWidget");
    setAttribute(Qt::WA_StyledBackground, true);
    buildUI();
}

void MessageWidget::buildUI()
{
    QVBoxLayout* outer = new QVBoxLayout(this);
    outer->setContentsMargins(m_message.showAuthor ? 16 : 72, m_message.showAuthor ? 8 : 1, 16, 1);
    outer->setSpacing(0);

    // Reply preview
    if (!m_message.replyToId.isEmpty()) {
        outer->addWidget(createReplyPreview());
    }

    QHBoxLayout* row = new QHBoxLayout();
    row->setSpacing(12);

    if (m_message.showAuthor) {
        // Avatar
        QWidget* avatarContainer = new QWidget();
        QVBoxLayout* avLay = new QVBoxLayout(avatarContainer);
        avLay->setContentsMargins(0, 0, 0, 0);
        m_avatarLabel = new QLabel();
        m_avatarLabel->setFixedSize(40, 40);
        m_avatarLabel->setCursor(Qt::PointingHandCursor);
        m_avatarLabel->setObjectName("avatar");

        // Generate avatar with initial (stable per-user color)
        QPixmap pm(40, 40);
        pm.fill(Qt::transparent);
        QPainter p(&pm);
        p.setRenderHint(QPainter::Antialiasing);
        p.setBrush(QColor("#222b3a"));
        p.setPen(Qt::NoPen);
        p.drawEllipse(0, 0, 40, 40);
        p.setPen(nameColor(m_message.author.username));
        QFont f = p.font(); f.setBold(true); f.setPointSize(13);
        p.setFont(f);
        p.drawText(QRect(0, 0, 40, 40), Qt::AlignCenter, m_message.author.initials());
        p.end();
        m_avatarLabel->setPixmap(pm);

        // Real uploaded picture takes over the initials once it arrives.
        if (!m_message.author.avatarUrl.isEmpty()) {
            AvatarCache::instance().applyCircle(m_avatarLabel, m_message.author.avatarUrl, 40);
        }

        avLay->addWidget(m_avatarLabel);
        row->addWidget(avatarContainer, 0, Qt::AlignTop);

        // Content column
        QVBoxLayout* col = new QVBoxLayout();
        col->setSpacing(2);

        QHBoxLayout* header = new QHBoxLayout();
        header->setSpacing(6);
        header->setContentsMargins(0, 0, 0, 0);

        m_authorLabel = new QLabel(m_message.author.username);
        m_authorLabel->setObjectName("author");
        if (!m_message.author.isBot) {
            // Give each user a stable name color
            m_authorLabel->setStyleSheet(
                QString("color: %1;").arg(nameColor(m_message.author.username).name()));
        }
        if (m_message.author.isBot) {
            m_authorLabel->setText(m_message.author.username + " [BOT]");
            m_authorLabel->setObjectName("authorBot");
        }
        header->addWidget(m_authorLabel);

        m_timestampLabel = new QLabel(m_message.createdAt.toLocalTime().toString("MM/dd/yyyy hh:mm AP"));
        m_timestampLabel->setObjectName("timestamp");
        header->addWidget(m_timestampLabel);

        m_editedLabel = new QLabel("(edited)");
        m_editedLabel->setObjectName("edited");
        m_editedLabel->setVisible(!m_message.editedAt.isEmpty());
        header->addWidget(m_editedLabel);

        header->addStretch();
        col->addLayout(header);

        m_contentLayout = new QVBoxLayout();
        m_contentLayout->setContentsMargins(0, 0, 0, 0);
        m_contentLayout->setSpacing(4);

        if (m_message.hasContent()) {
            m_contentLabel = new QLabel();
            m_contentLabel->setObjectName("content");
            m_contentLabel->setWordWrap(true);
            m_contentLabel->setTextFormat(Qt::RichText);
            m_contentLabel->setText(Markdown::renderToHtml(m_message.content));
            m_contentLabel->setOpenExternalLinks(true);
            m_contentLabel->setTextInteractionFlags(Qt::TextSelectableByMouse | Qt::LinksAccessibleByMouse);
            m_contentLayout->addWidget(m_contentLabel);

            // Edit input (hidden)
            m_contentEdit = new QTextEdit();
            m_contentEdit->setObjectName("editInput");
            m_contentEdit->setMaximumHeight(80);
            m_contentEdit->setPlainText(m_message.content);
            m_contentEdit->hide();
            m_contentLayout->addWidget(m_contentEdit);
        }

        col->addLayout(m_contentLayout);

        // Attachments + embeds + "Seen" (DM only)
        appendAttachments(m_contentLayout);

        // Reactions
        m_reactionsWidget = new QWidget();
        m_reactionsLayout = new QHBoxLayout(m_reactionsWidget);
        m_reactionsLayout->setContentsMargins(0, 4, 0, 0);
        m_reactionsLayout->setSpacing(4);
        m_reactionsLayout->addStretch();
        col->addWidget(m_reactionsWidget);

        buildReactions();

        col->addStretch();
        row->addLayout(col, 1);
    } else {
        // Continuation message - show timestamp on hover
        QLabel* hoverTs = new QLabel(m_message.createdAt.toLocalTime().toString("hh:mm AP"));
        hoverTs->setObjectName("hoverTs");
        hoverTs->setFixedWidth(60);
        hoverTs->setVisible(false);
        row->addWidget(hoverTs, 0, Qt::AlignTop);

        QVBoxLayout* col = new QVBoxLayout();
        col->setContentsMargins(0, 0, 0, 0);
        col->setSpacing(2);

        m_contentLayout = new QVBoxLayout();
        col->addLayout(m_contentLayout);

        if (m_message.hasContent()) {
            m_contentLabel = new QLabel();
            m_contentLabel->setObjectName("content");
            m_contentLabel->setWordWrap(true);
            m_contentLabel->setTextFormat(Qt::RichText);
            m_contentLabel->setText(Markdown::renderToHtml(m_message.content));
            m_contentLabel->setOpenExternalLinks(true);
            m_contentLabel->setTextInteractionFlags(Qt::TextSelectableByMouse | Qt::LinksAccessibleByMouse);
            m_contentLayout->addWidget(m_contentLabel);

            m_contentEdit = new QTextEdit();
            m_contentEdit->setObjectName("editInput");
            m_contentEdit->setMaximumHeight(80);
            m_contentEdit->setPlainText(m_message.content);
            m_contentEdit->hide();
            m_contentLayout->addWidget(m_contentEdit);
        }

        appendAttachments(m_contentLayout);

        m_reactionsWidget = new QWidget();
        m_reactionsLayout = new QHBoxLayout(m_reactionsWidget);
        m_reactionsLayout->setContentsMargins(0, 4, 0, 0);
        m_reactionsLayout->setSpacing(4);
        m_reactionsLayout->addStretch();
        col->addWidget(m_reactionsWidget);
        buildReactions();

        col->addStretch();
        row->addLayout(col, 1);
    }

    outer->addLayout(row);

    setStyleSheet(R"(
        #MessageWidget { border-radius: 4px; }
        #MessageWidget:hover { background-color: #2e3035; }
        QLabel#author { color: #f2f3f5; font-weight: bold; font-size: 15px; }
        QLabel#authorBot { color: #5865f2; font-weight: bold; font-size: 15px; }
        QLabel#timestamp { color: #949ba4; font-size: 11px; }
        QLabel#edited { color: #949ba4; font-size: 11px; font-style: italic; }
        QLabel#content { color: #dbdee1; font-size: 15px; background: transparent; }
        QLabel#replyPreview { color: #b5bac1; font-size: 12px; padding: 2px 0; border-left: 2px solid #5865f2; padding-left: 8px; }
        QLabel#attachment { color: #00a8fc; font-size: 13px; padding: 4px; background: #1e1f22; border-radius: 4px; }
        QLabel#attachmentImage { background: #1e1f22; border-radius: 8px; padding: 3px; }
        QLabel#seenLabel { color: #949ba4; font-size: 11px; }
        QLabel#embed { color: #dbdee1; font-size: 14px; padding: 8px; background: #2b2d31; border-left: 4px solid #5865f2; border-radius: 4px; }
        QLabel#hoverTs { color: #949ba4; font-size: 10px; }
        QTextEdit#editInput { background: #1e1f22; border: 1px solid #5865f2; border-radius: 6px; color: #dbdee1; padding: 6px; font-size: 14px; }
        QPushButton#reactionBtn {
            background: #2b2d31; border: 1px solid #3a3c42; border-radius: 12px;
            padding: 2px 8px; color: #dbdee1; font-size: 13px;
        }
        QPushButton#reactionBtn:hover { background: #35373c; border-color: #5865f2; }
        QPushButton#reactionBtnOwn { background: rgba(88,101,242,0.25); border: 1px solid #5865f2; border-radius: 12px; padding: 2px 8px; color: #dbdee1; font-size: 13px; }
        QPushButton#addReaction { background: transparent; border: 1px solid #3a3c42; border-radius: 12px; padding: 2px 8px; color: #949ba4; font-size: 13px; }
        QPushButton#addReaction:hover { border-color: #5865f2; color: #dbdee1; }
    )");

    // This message @mentions the signed-in user: tint it so it is easy to spot.
    if (m_message.mentionedMe) {
        setStyleSheet(styleSheet() + R"(
            #MessageWidget { background-color: rgba(88,101,242,0.12); border-left: 3px solid #5865f2; }
        )");
    }
}

void MessageWidget::appendAttachments(QVBoxLayout* layout)
{
    for (const Attachment& att : m_message.attachments) {
        const bool isImage = att.contentType.startsWith("image/");
        QLabel* label = new QLabel();
        label->setCursor(Qt::PointingHandCursor);
        label->setProperty("openUrl", att.url);
        label->installEventFilter(this);

        if (isImage) {
            label->setObjectName("attachmentImage");
            label->setMinimumHeight(28);
            label->setToolTip("Click to open " + att.filename);
            AvatarCache::instance().applyImage(label, att.url, 320);
        } else {
            label->setObjectName("attachment");
            label->setText(QString("📎 %1 (%2 KB)").arg(
                att.filename, QString::number(qMax(1, att.size / 1024))));
            label->setToolTip("Click to download " + att.filename);
        }
        layout->addWidget(label);
    }

    // Embeds
    for (const Embed& emb : m_message.embeds) {
        QLabel* embLabel = new QLabel();
        embLabel->setObjectName("embed");
        embLabel->setWordWrap(true);
        embLabel->setTextFormat(Qt::RichText);
        // Embeds can be authored by bots/other users: escape before RichText.
        QString html = "<b>" + emb.title.toHtmlEscaped() + "</b>";
        if (!emb.description.isEmpty()) html += "<br/>" + emb.description.toHtmlEscaped();
        embLabel->setText(html);
        layout->addWidget(embLabel);
    }

    // "Seen" receipt (DMs only, own messages)
    if (m_message.dmSeen) {
        QLabel* seen = new QLabel("Seen");
        seen->setObjectName("seenLabel");
        layout->addWidget(seen);
    }
}

bool MessageWidget::eventFilter(QObject* obj, QEvent* event)
{
    if (event->type() == QEvent::MouseButtonRelease) {
        const QString url = obj->property("openUrl").toString();
        if (!url.isEmpty()) {
            QDesktopServices::openUrl(QUrl(ApiClient::serverOrigin() + url));
            return true;
        }
    }
    return QWidget::eventFilter(obj, event);
}

QWidget* MessageWidget::createReplyPreview()
{
    QWidget* w = new QWidget();
    QVBoxLayout* lay = new QVBoxLayout(w);
    lay->setContentsMargins(0, 0, 0, 2);
    lay->setSpacing(0);

    QLabel* label = new QLabel();
    label->setObjectName("replyPreview");
    label->setTextFormat(Qt::RichText);
    const QString author = m_message.replyToAuthor.isEmpty()
        ? QStringLiteral("Unknown") : m_message.replyToAuthor;
    const QString text = QString("<b>%1</b> %2")
        .arg(author.toHtmlEscaped(),
             Markdown::truncate(m_message.replyToContent, 100).toHtmlEscaped());
    label->setText(text);
    lay->addWidget(label);
    return w;
}

void MessageWidget::buildReactions()
{
    // Clear existing (except stretch)
    while (m_reactionsLayout->count() > 1) {
        QLayoutItem* item = m_reactionsLayout->takeAt(0);
        if (item->widget()) item->widget()->deleteLater();
    }

    for (const Reaction& r : m_message.reactions) {
        QPushButton* btn = new QPushButton();
        btn->setText(QString("%1 %2").arg(r.emoji).arg(r.count));
        btn->setObjectName(r.me ? "reactionBtnOwn" : "reactionBtn");
        btn->setCursor(Qt::PointingHandCursor);
        connect(btn, &QPushButton::clicked, this, [this, r]() { onReactionClicked(r.emoji); });
        m_reactionsLayout->insertWidget(m_reactionsLayout->count() - 1, btn);
    }

    // Add reaction button
    QPushButton* addBtn = new QPushButton("😊+");
    addBtn->setObjectName("addReaction");
    addBtn->setCursor(Qt::PointingHandCursor);
    addBtn->setToolTip("Add reaction");
    connect(addBtn, &QPushButton::clicked, this, [this]() {
        onReactionClicked("👍");
    });
    m_reactionsLayout->insertWidget(m_reactionsLayout->count() - 1, addBtn);
}

void MessageWidget::onReactionClicked(const QString& emoji)
{
    for (const Reaction& r : m_message.reactions) {
        if (r.emoji == emoji && r.me) {
            emit removeReactionRequested(m_message, emoji);
            return;
        }
    }
    emit reactionRequested(m_message, emoji);
}

void MessageWidget::contextMenuEvent(QContextMenuEvent* event)
{
    QMenu menu(this);
    menu.setStyleSheet("QMenu { background: #2b2d31; color: #dbdee1; border: 1px solid #3a3c42; }"
                       "QMenu::item:selected { background: #5865f2; }");

    menu.addAction("Reply", [this]() { emit replyRequested(m_message); });
    menu.addAction("Copy Text", [this]() {
        QApplication::clipboard()->setText(m_message.content);
    });

    if (m_message.isOwn) {
        menu.addSeparator();
        menu.addAction("Edit", [this]() { toggleEdit(); });
        menu.addAction("Delete", [this]() { emit deleteRequested(m_message); });
    }

    menu.addSeparator();
    menu.addAction("Copy Message ID", [this]() {
        QApplication::clipboard()->setText(m_message.id);
    });

    menu.exec(event->globalPos());
}

void MessageWidget::mouseDoubleClickEvent(QMouseEvent* event)
{
    if (m_message.isOwn && m_contentEdit) {
        toggleEdit();
    }
    QWidget::mouseDoubleClickEvent(event);
}

void MessageWidget::toggleEdit()
{
    if (!m_contentEdit) return;
    updateEditState(!m_editing);
}

void MessageWidget::updateEditState(bool editing)
{
    m_editing = editing;
    if (m_contentLabel) m_contentLabel->setVisible(!editing);
    if (m_contentEdit) m_contentEdit->setVisible(editing);

    if (editing && m_contentEdit) {
        m_contentEdit->setFocus();
        m_contentEdit->selectAll();

        // Connect Enter/Escape
        connect(m_contentEdit, &QTextEdit::textChanged, this, [this]() {}, Qt::UniqueConnection);
    } else if (!editing && m_contentEdit) {
        QString newContent = m_contentEdit->toPlainText();
        if (newContent != m_message.content && !newContent.trimmed().isEmpty()) {
            m_message.content = newContent;
            if (m_contentLabel) {
                m_contentLabel->setText(Markdown::renderToHtml(newContent));
            }
            m_editedLabel->show();
            emit editRequested(m_message);
        }
        m_contentEdit->hide();
    }
}

void MessageWidget::setCompact(bool compact)
{
    m_compact = compact;
    if (compact) {
        setContentsMargins(0, 0, 0, 0);
    }
}

void MessageWidget::setReplyHighlight(bool highlight)
{
    setProperty("highlight", highlight);
    style()->unpolish(this);
    style()->polish(this);
}