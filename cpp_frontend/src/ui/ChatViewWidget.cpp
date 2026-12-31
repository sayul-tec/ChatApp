#include "ChatViewWidget.h"
#include "MessageWidget.h"
#include "../utils/EmojiPicker.h"
#include <QVBoxLayout>
#include <QHBoxLayout>
#include <QScrollArea>
#include <QTextEdit>
#include <QLineEdit>
#include <QLabel>
#include <QFrame>
#include <QPushButton>
#include <QScrollBar>
#include <QKeyEvent>
#include <QTimer>

ChatViewWidget::ChatViewWidget(QWidget *parent)
    : QWidget(parent)
{
    setObjectName("ChatView");
    setAttribute(Qt::WA_StyledBackground, true);
    setupUI();
}

void ChatViewWidget::setupUI()
{
    QVBoxLayout* root = new QVBoxLayout(this);
    root->setContentsMargins(0, 0, 0, 0);
    root->setSpacing(0);

    // Header
    QFrame* header = new QFrame();
    header->setObjectName("chatHeader");
    QHBoxLayout* headerLay = new QHBoxLayout(header);
    headerLay->setContentsMargins(16, 12, 16, 12);

    QLabel* hash = new QLabel("#");
    hash->setObjectName("channelIcon");
    headerLay->addWidget(hash);

    QVBoxLayout* nameCol = new QVBoxLayout();
    nameCol->setSpacing(0);
    m_channelNameLabel = new QLabel("channel");
    m_channelNameLabel->setObjectName("channelName");
    nameCol->addWidget(m_channelNameLabel);
    m_topicLabel = new QLabel("");
    m_topicLabel->setObjectName("channelTopic");
    m_topicLabel->setVisible(false);
    nameCol->addWidget(m_topicLabel);
    headerLay->addLayout(nameCol);
    headerLay->addStretch();

    // Header icon buttons + search box (Discord-style)
    QPushButton* bellBtn = new QPushButton("🔔");
    bellBtn->setObjectName("chatHeaderBtn");
    bellBtn->setCursor(Qt::PointingHandCursor);
    bellBtn->setToolTip("Notifications");
    connect(bellBtn, &QPushButton::clicked, this, &ChatViewWidget::notificationsRequested);
    headerLay->addWidget(bellBtn);

    QPushButton* membersBtn = new QPushButton("👥");
    membersBtn->setObjectName("chatHeaderBtn");
    membersBtn->setCursor(Qt::PointingHandCursor);
    membersBtn->setToolTip("Members — kick, ban and invites");
    connect(membersBtn, &QPushButton::clicked, this, &ChatViewWidget::membersRequested);
    headerLay->addWidget(membersBtn);

    QPushButton* inviteBtn = new QPushButton("🔗");
    inviteBtn->setObjectName("chatHeaderBtn");
    inviteBtn->setCursor(Qt::PointingHandCursor);
    inviteBtn->setToolTip("Invite people to this server");
    connect(inviteBtn, &QPushButton::clicked, this, &ChatViewWidget::inviteRequested);
    headerLay->addWidget(inviteBtn);

    m_searchEdit = new QLineEdit();
    m_searchEdit->setObjectName("chatSearch");
    m_searchEdit->setPlaceholderText("Search...");
    m_searchEdit->setClearButtonEnabled(true);
    connect(m_searchEdit, &QLineEdit::returnPressed, this, [this]() {
        emit searchRequested(m_searchEdit->text().trimmed());
    });
    headerLay->addWidget(m_searchEdit);

    root->addWidget(header);

    // Messages area
    m_scrollArea = new QScrollArea();
    m_scrollArea->setObjectName("messagesScroll");
    m_scrollArea->setWidgetResizable(true);
    m_scrollArea->setHorizontalScrollBarPolicy(Qt::ScrollBarAlwaysOff);
    m_scrollArea->setFrameShape(QFrame::NoFrame);

    m_messagesContainer = new QWidget();
    m_messagesContainer->setObjectName("messagesContainer");
    m_messagesContainer->setAttribute(Qt::WA_StyledBackground, true);
    m_messagesLayout = new QVBoxLayout(m_messagesContainer);
    m_messagesLayout->setContentsMargins(0, 16, 0, 16);
    m_messagesLayout->setSpacing(0);
    m_messagesLayout->addStretch();

    m_scrollArea->setWidget(m_messagesContainer);
    root->addWidget(m_scrollArea, 1);

    connect(m_scrollArea->verticalScrollBar(), &QScrollBar::rangeChanged,
            this, [this]() { if (m_atBottom) scrollToBottom(); });
    connect(m_scrollArea->verticalScrollBar(), &QScrollBar::valueChanged,
            this, [this](int value) {
        QScrollBar* sb = m_scrollArea->verticalScrollBar();
        m_atBottom = (value >= sb->maximum() - 50);
    });

    // Typing indicator
    m_typingLabel = new QLabel("");
    m_typingLabel->setObjectName("typingLabel");
    m_typingLabel->setContentsMargins(16, 4, 16, 0);
    m_typingLabel->hide();
    root->addWidget(m_typingLabel);

    // Reply bar
    m_replyBar = new QWidget();
    m_replyBar->setObjectName("replyBar");
    m_replyBar->setAttribute(Qt::WA_StyledBackground, true);
    QHBoxLayout* replyLay = new QHBoxLayout(m_replyBar);
    replyLay->setContentsMargins(16, 6, 16, 6);
    m_replyBarLabel = new QLabel();
    m_replyBarLabel->setObjectName("replyBarLabel");
    replyLay->addWidget(m_replyBarLabel, 1);
    QPushButton* cancelReply = new QPushButton("✕");
    cancelReply->setObjectName("replyCancel");
    cancelReply->setCursor(Qt::PointingHandCursor);
    connect(cancelReply, &QPushButton::clicked, this, [this]() {
        m_replyToId.clear();
        m_replyBar->hide();
    });
    replyLay->addWidget(cancelReply);
    m_replyBar->hide();
    root->addWidget(m_replyBar);

    // Pending attachment bar
    m_attachBar = new QWidget();
    m_attachBar->setObjectName("attachBar");
    m_attachBar->setAttribute(Qt::WA_StyledBackground, true);
    QHBoxLayout* attachLay = new QHBoxLayout(m_attachBar);
    attachLay->setContentsMargins(16, 6, 16, 6);
    m_attachBarLabel = new QLabel();
    m_attachBarLabel->setObjectName("attachBarLabel");
    attachLay->addWidget(m_attachBarLabel, 1);
    QPushButton* cancelAttach = new QPushButton("✕");
    cancelAttach->setObjectName("replyCancel");
    cancelAttach->setCursor(Qt::PointingHandCursor);
    connect(cancelAttach, &QPushButton::clicked, this, [this]() {
        m_pendingAttachment = QJsonObject();
        m_attachBar->hide();
    });
    attachLay->addWidget(cancelAttach);
    m_attachBar->hide();
    root->addWidget(m_attachBar);

    // Input area — a rounded pill with + / emoji inside, send button outside.
    QHBoxLayout* inputRow = new QHBoxLayout();
    inputRow->setContentsMargins(16, 8, 16, 14);
    inputRow->setSpacing(8);

    m_inputFrame = new QFrame();
    m_inputFrame->setObjectName("inputFrame");
    QHBoxLayout* inputLay = new QHBoxLayout(m_inputFrame);
    inputLay->setContentsMargins(14, 5, 8, 5);
    inputLay->setSpacing(6);

    QPushButton* attachBtn = new QPushButton("＋");
    attachBtn->setObjectName("inputBtn");
    attachBtn->setCursor(Qt::PointingHandCursor);
    attachBtn->setFixedSize(32, 32);
    attachBtn->setToolTip("Attach a picture or file");
    inputLay->addWidget(attachBtn, 0, Qt::AlignBottom);
    connect(attachBtn, &QPushButton::clicked, this, &ChatViewWidget::attachRequested);

    m_inputEdit = new QTextEdit();
    m_inputEdit->setObjectName("messageInput");
    m_inputEdit->setPlaceholderText("Message #channel");
    m_inputEdit->setMaximumHeight(120);
    m_inputEdit->setAcceptRichText(false);
    // Enter sends, Shift+Enter inserts a newline (Discord-style)
    m_inputEdit->installEventFilter(this);
    connect(m_inputEdit, &QTextEdit::textChanged, this, &ChatViewWidget::onInputChanged);
    inputLay->addWidget(m_inputEdit, 1);

    QPushButton* emojiBtn = new QPushButton("😊");
    emojiBtn->setObjectName("inputBtn");
    emojiBtn->setCursor(Qt::PointingHandCursor);
    emojiBtn->setFixedSize(32, 32);
    emojiBtn->setToolTip("Emoji");
    inputLay->addWidget(emojiBtn, 0, Qt::AlignBottom);

    inputRow->addWidget(m_inputFrame, 1);

    QPushButton* sendBtn = new QPushButton("➤");
    sendBtn->setObjectName("sendBtn");
    sendBtn->setCursor(Qt::PointingHandCursor);
    sendBtn->setFixedSize(40, 40);
    sendBtn->setToolTip("Send");
    inputRow->addWidget(sendBtn, 0, Qt::AlignBottom);

    root->addLayout(inputRow);

    connect(sendBtn, &QPushButton::clicked, this, &ChatViewWidget::onSendClicked);

    // Emoji picker (popup)
    m_emojiPicker = new EmojiPicker(this);
    m_emojiPicker->setTargetInput(nullptr);
    m_emojiPicker->setWindowFlags(Qt::Popup);
    m_emojiPicker->setFixedSize(380, 400);
    m_emojiPicker->hide();

    connect(emojiBtn, &QPushButton::clicked, this, [this]() {
        if (m_emojiPicker->isVisible()) {
            m_emojiPicker->hide();
        } else {
            m_emojiPicker->move(mapToGlobal(QPoint(m_inputFrame->x(), m_inputFrame->y() - 410)));
            m_emojiPicker->show();
        }
    });
    connect(m_emojiPicker, &EmojiPicker::emojiSelected, this, [this](const QString& emoji) {
        m_inputEdit->insertPlainText(emoji);
        m_inputEdit->setFocus();
    });

}

void ChatViewWidget::setChannelName(const QString& name, const QString& topic)
{
    m_channelNameLabel->setText(name);
    m_inputEdit->setPlaceholderText("Message #" + name);
    if (!topic.isEmpty()) {
        m_topicLabel->setText(topic);
        m_topicLabel->show();
    } else {
        m_topicLabel->hide();
    }
}

void ChatViewWidget::clearMessages()
{
    // Remove all widgets except the stretch
    while (m_messagesLayout->count() > 1) {
        QLayoutItem* item = m_messagesLayout->takeAt(0);
        if (item->widget()) item->widget()->deleteLater();
    }
    m_messages.clear();
    m_lastDateSeparator = QDateTime();
}

void ChatViewWidget::addMessage(const Message& message)
{
    addDateSeparator(message.createdAt);

    Message copy = message;
    // Determine if this is a continuation (same author, within 5 min)
    bool isContinuation = false;
    if (!m_messages.isEmpty()) {
        const Message& prev = m_messages.last();
        isContinuation = prev.authorId == message.authorId
            && !message.isSystemMessage()
            && prev.createdAt.secsTo(message.createdAt) < 300
            && prev.channelId == message.channelId;
    }
    copy.showAuthor = !isContinuation;
    copy.mentionedMe = !copy.mentions.isEmpty() && copy.mentions.contains(m_currentUsername);
    m_messages.append(copy);

    MessageWidget* widget = makeMessageWidget(copy);
    m_messagesLayout->insertWidget(m_messagesLayout->count() - 1, widget);
    scrollToBottom();
}

MessageWidget* ChatViewWidget::makeMessageWidget(const Message& message)
{
    MessageWidget* widget = new MessageWidget(message);
    connect(widget, &MessageWidget::replyRequested, this, [this](const Message& msg) {
        m_replyToId = msg.id;
        m_replyToContent = msg.content;
        m_replyToAuthor = msg.author.username;
        m_replyBarLabel->setText(QString("Replying to <b>%1</b>: %2")
            .arg(msg.author.username, msg.content.left(60)));
        m_replyBar->show();
        m_inputEdit->setFocus();
    });
    connect(widget, &MessageWidget::editRequested, this, [this](const Message& msg) {
        emit editMessageRequested(msg.id, msg.content);
    });
    connect(widget, &MessageWidget::deleteRequested, this, [this](const Message& msg) {
        emit deleteMessageRequested(msg.id);
    });
    connect(widget, &MessageWidget::reactionRequested, this, [this](const Message& msg, const QString& emoji) {
        emit reactionRequested(msg.id, emoji);
    });
    connect(widget, &MessageWidget::removeReactionRequested, this, [this](const Message& msg, const QString& emoji) {
        emit removeReactionRequested(msg.id, emoji);
    });
    connect(widget, &MessageWidget::userAvatarClicked, this, [this](const QString& userId) {
        // handled by parent
    });
    return widget;
}

void ChatViewWidget::addDateSeparator(const QDateTime& date)
{
    if (m_lastDateSeparator.isValid() && m_lastDateSeparator.date() == date.date()) return;
    m_lastDateSeparator = date;

    QWidget* sep = new QWidget();
    QHBoxLayout* lay = new QHBoxLayout(sep);
    lay->setContentsMargins(16, 12, 16, 12);

    QFrame* line1 = new QFrame();
    line1->setObjectName("dateLine");
    line1->setFixedHeight(1);
    line1->setSizePolicy(QSizePolicy::Expanding, QSizePolicy::Fixed);
    lay->addWidget(line1, 0, Qt::AlignVCenter);

    QLabel* dateLabel = new QLabel(date.toLocalTime().toString("MMMM d, yyyy"));
    dateLabel->setObjectName("dateSep");
    lay->addWidget(dateLabel);

    QFrame* line2 = new QFrame();
    line2->setObjectName("dateLine");
    line2->setFixedHeight(1);
    line2->setSizePolicy(QSizePolicy::Expanding, QSizePolicy::Fixed);
    lay->addWidget(line2, 0, Qt::AlignVCenter);

    m_messagesLayout->insertWidget(m_messagesLayout->count() - 1, sep);
}

void ChatViewWidget::updateMessage(const Message& message)
{
    for (Message& m : m_messages) {
        if (m.id == message.id) {
            m.content = message.content;
            m.editedAt = QDateTime::currentDateTime().toString(Qt::ISODate);
            break;
        }
    }
    rebuildMessageWidget(message.id);
}

void ChatViewWidget::removeMessage(const QString& messageId)
{
    for (int i = 0; i < m_messages.size(); ++i) {
        if (m_messages[i].id == messageId) {
            m_messages.removeAt(i);
            break;
        }
    }
    for (int i = 0; i < m_messagesLayout->count(); ++i) {
        auto* mw = qobject_cast<MessageWidget*>(m_messagesLayout->itemAt(i)->widget());
        if (mw && mw->messageId() == messageId) {
            m_messagesLayout->takeAt(i)->widget()->deleteLater();
            break;
        }
    }
}

void ChatViewWidget::setReactionState(const QString& messageId, const Reaction& reaction)
{
    if (reaction.emoji.isEmpty()) return;

    for (Message& m : m_messages) {
        if (m.id != messageId) continue;

        int idx = -1;
        for (int i = 0; i < m.reactions.size(); ++i) {
            if (m.reactions[i].emoji == reaction.emoji) { idx = i; break; }
        }

        if (reaction.count <= 0) {
            if (idx >= 0) m.reactions.removeAt(idx);
        } else if (idx >= 0) {
            m.reactions[idx] = reaction;
        } else {
            m.reactions.append(reaction);
        }
        rebuildMessageWidget(messageId);
        return;
    }
}

void ChatViewWidget::rebuildMessageWidget(const QString& messageId)
{
    const Message* stored = nullptr;
    for (const Message& m : m_messages) {
        if (m.id == messageId) { stored = &m; break; }
    }
    if (!stored) return;

    for (int j = 0; j < m_messagesLayout->count(); ++j) {
        auto* mw = qobject_cast<MessageWidget*>(m_messagesLayout->itemAt(j)->widget());
        if (mw && mw->messageId() == messageId) {
            const int idx = m_messagesLayout->indexOf(mw);
            if (idx < 0) return;
            m_messagesLayout->removeWidget(mw);
            mw->deleteLater();
            m_messagesLayout->insertWidget(idx, makeMessageWidget(*stored));
            return;
        }
    }
}

void ChatViewWidget::setDmSeenUpTo(const QDateTime& readAt)
{
    // Mark the newest own message at or before readAt as "Seen" (only that one).
    QString target;
    if (readAt.isValid()) {
        for (int i = m_messages.size() - 1; i >= 0; --i) {
            const Message& m = m_messages[i];
            if (m.isOwn && m.createdAt.isValid() && m.createdAt <= readAt) {
                target = m.id;
                break;
            }
        }
    }

    QString lastChanged;
    for (Message& m : m_messages) {
        if (!m.isOwn) continue;
        const bool seen = (m.id == target);
        if (m.dmSeen != seen) {
            m.dmSeen = seen;
            lastChanged = m.id;
        }
    }
    if (!lastChanged.isEmpty()) rebuildMessageWidget(lastChanged);
}

void ChatViewWidget::setPendingAttachment(const QJsonObject& attach, const QString& displayName)
{
    m_pendingAttachment = attach;
    if (attach.isEmpty()) {
        m_attachBar->hide();
        return;
    }
    const int size = attach["size"].toInt();
    m_attachBarLabel->setText(QString("📎 <b>%1</b> (%2 KB) — press Enter to send")
        .arg(displayName.isEmpty() ? attach["filename"].toString() : displayName)
        .arg(qMax(1, size / 1024)));
    m_attachBar->show();
    m_inputEdit->setFocus();
}

QJsonObject ChatViewWidget::takePendingAttachment()
{
    QJsonObject out = m_pendingAttachment;
    m_pendingAttachment = QJsonObject();
    m_attachBar->hide();
    return out;
}

void ChatViewWidget::setTypingUsers(const QStringList& users)
{
    if (users.isEmpty()) {
        m_typingLabel->hide();
        return;
    }
    QString text;
    if (users.size() == 1) text = users[0] + " is typing...";
    else if (users.size() == 2) text = users[0] + " and " + users[1] + " are typing...";
    else text = "Several people are typing...";
    m_typingLabel->setText("💬 " + text);
    m_typingLabel->show();
}

void ChatViewWidget::scrollToBottom()
{
    m_atBottom = true;
    QTimer::singleShot(10, this, [this]() {
        m_scrollArea->verticalScrollBar()->setValue(m_scrollArea->verticalScrollBar()->maximum());
    });
}

bool ChatViewWidget::eventFilter(QObject* obj, QEvent* event)
{
    if (obj == m_inputEdit && event->type() == QEvent::KeyPress) {
        QKeyEvent* keyEvent = static_cast<QKeyEvent*>(event);
        if (keyEvent->key() == Qt::Key_Return || keyEvent->key() == Qt::Key_Enter) {
            if (keyEvent->modifiers() & Qt::ShiftModifier) {
                return false; // Shift+Enter: let QTextEdit insert a newline
            }
            onSendClicked();
            return true; // Enter: consume the key so no newline is inserted
        }
    }
    return QWidget::eventFilter(obj, event);
}

void ChatViewWidget::onSendClicked()
{
    QString text = m_inputEdit->toPlainText().trimmed();
    if (text.isEmpty() && m_pendingAttachment.isEmpty()) return;

    emit sendMessageRequested(text, m_replyToId);
    // The listener grabs the attachment synchronously while handling the signal.
    m_pendingAttachment = QJsonObject();
    m_attachBar->hide();
    m_inputEdit->clear();
    m_replyToId.clear();
    m_replyBar->hide();
    m_typingSent = false;
    emit typingStopped();
}

void ChatViewWidget::onInputChanged()
{
    if (!m_typingSent && !m_inputEdit->toPlainText().isEmpty()) {
        m_typingSent = true;
        emit typingStarted();
    } else if (m_typingSent && m_inputEdit->toPlainText().isEmpty()) {
        m_typingSent = false;
        emit typingStopped();
    }
}

Message* ChatViewWidget::findMessage(const QString& id)
{
    for (Message& m : m_messages) {
        if (m.id == id) return &m;
    }
    return nullptr;
}

void ChatViewWidget::resizeEvent(QResizeEvent* event)
{
    QWidget::resizeEvent(event);
    if (m_atBottom) scrollToBottom();
}