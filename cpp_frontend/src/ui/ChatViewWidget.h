#ifndef CHATVIEWWIDGET_H
#define CHATVIEWWIDGET_H

#include <QWidget>
#include <QVector>
#include "../models/Message.h"

class QVBoxLayout;
class QScrollArea;
class QLineEdit;
class QLabel;
class QFrame;
class QTextEdit;
class EmojiPicker;
class MessageWidget;

class ChatViewWidget : public QWidget
{
    Q_OBJECT

public:
    explicit ChatViewWidget(QWidget *parent = nullptr);
    ~ChatViewWidget() override = default;

    void setChannelName(const QString& name, const QString& topic);
    void clearMessages();
    void addMessage(const Message& message);
    void updateMessage(const Message& message);
    void removeMessage(const QString& messageId);
    // Live reaction update: replaces the whole chip state for one emoji
    // (count 0 removes it). me/userIds come from the server's user list.
    void setReactionState(const QString& messageId, const Reaction& reaction);
    // DM "Seen": marks the newest own message at or before readAt.
    void setDmSeenUpTo(const QDateTime& readAt);
    // Pending attachment: shown above the input until the message is sent.
    void setPendingAttachment(const QJsonObject& attach, const QString& displayName);
    QJsonObject takePendingAttachment();
    void setCurrentUsername(const QString& username) { m_currentUsername = username; }
    void setTypingUsers(const QStringList& users);
    void scrollToBottom();

signals:
    void sendMessageRequested(const QString& content, const QString& replyToId);
    void attachRequested();
    // Header buttons + search box (Discord-style header row).
    void notificationsRequested();
    void membersRequested();
    void inviteRequested();
    void searchRequested(const QString& query);
    void editMessageRequested(const QString& messageId, const QString& content);
    void deleteMessageRequested(const QString& messageId);
    void reactionRequested(const QString& messageId, const QString& emoji);
    void removeReactionRequested(const QString& messageId, const QString& emoji);
    void typingStarted();
    void typingStopped();

private slots:
    void onSendClicked();
    void onInputChanged();

protected:
    void resizeEvent(QResizeEvent* event) override;
    bool eventFilter(QObject* obj, QEvent* event) override;

private:
    void setupUI();
    Message* findMessage(const QString& id);
    void addDateSeparator(const QDateTime& date);
    MessageWidget* makeMessageWidget(const Message& message);
    void rebuildMessageWidget(const QString& messageId);

    QVBoxLayout* m_messagesLayout = nullptr;
    QScrollArea* m_scrollArea = nullptr;
    QWidget* m_messagesContainer = nullptr;
    QTextEdit* m_inputEdit = nullptr;
    QLabel* m_channelNameLabel = nullptr;
    QLabel* m_topicLabel = nullptr;
    QLabel* m_typingLabel = nullptr;
    QFrame* m_inputFrame = nullptr;
    QLineEdit* m_searchEdit = nullptr;
    EmojiPicker* m_emojiPicker = nullptr;
    QWidget* m_replyBar = nullptr;
    QLabel* m_replyBarLabel = nullptr;
    QWidget* m_attachBar = nullptr;
    QLabel* m_attachBarLabel = nullptr;
    QJsonObject m_pendingAttachment;

    QVector<Message> m_messages;
    QString m_replyToId;
    QString m_replyToContent;
    QString m_replyToAuthor;
    QString m_currentUsername;
    bool m_atBottom = true;
    QDateTime m_lastDateSeparator;
    bool m_typingSent = false;
};

#endif // CHATVIEWWIDGET_H