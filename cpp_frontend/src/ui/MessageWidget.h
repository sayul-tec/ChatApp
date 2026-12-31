#ifndef MESSAGEWIDGET_H
#define MESSAGEWIDGET_H

#include <QWidget>
#include "../models/Message.h"

class QLabel;
class QTextEdit;
class QHBoxLayout;
class QVBoxLayout;
class QMenu;

class MessageWidget : public QWidget
{
    Q_OBJECT

public:
    explicit MessageWidget(const Message& message, QWidget *parent = nullptr);
    ~MessageWidget() override = default;

    QString messageId() const { return m_message.id; }
    const Message& message() const { return m_message; }

    void setCompact(bool compact);
    void setReplyHighlight(bool highlight);

signals:
    void replyRequested(const Message& message);
    void editRequested(const Message& message);
    void deleteRequested(const Message& message);
    void reactionRequested(const Message& message, const QString& emoji);
    void removeReactionRequested(const Message& message, const QString& emoji);
    void userAvatarClicked(const QString& userId);
    void copyContent();

protected:
    void contextMenuEvent(QContextMenuEvent* event) override;
    void mouseDoubleClickEvent(QMouseEvent* event) override;
    bool eventFilter(QObject* obj, QEvent* event) override;

private slots:
    void onReactionClicked(const QString& emoji);
    void toggleEdit();

private:
    void buildUI();
    void buildReactions();
    void appendAttachments(QVBoxLayout* layout);
    void updateEditState(bool editing);
    QWidget* createAvatarWidget();
    QWidget* createReplyPreview();

    Message m_message;
    QLabel* m_avatarLabel = nullptr;
    QLabel* m_authorLabel = nullptr;
    QLabel* m_timestampLabel = nullptr;
    QTextEdit* m_contentEdit = nullptr;
    QLabel* m_contentLabel = nullptr;
    QLabel* m_editedLabel = nullptr;
    QLabel* m_replyPreview = nullptr;
    QWidget* m_reactionsWidget = nullptr;
    QHBoxLayout* m_reactionsLayout = nullptr;
    QVBoxLayout* m_contentLayout = nullptr;
    bool m_compact = false;
    bool m_editing = false;
};

#endif // MESSAGEWIDGET_H