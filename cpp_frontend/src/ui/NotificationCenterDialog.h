#ifndef NOTIFICATIONCENTERDIALOG_H
#define NOTIFICATIONCENTERDIALOG_H

#include <QDialog>

class ApiClient;
class QListWidget;

// The bell: unread + recent notifications. Clicking a row jumps to the chat
// it came from (when the notification carries chat ids).
class NotificationCenterDialog : public QDialog
{
    Q_OBJECT

public:
    explicit NotificationCenterDialog(ApiClient* api, QWidget* parent = nullptr);

    void refresh();

signals:
    // All notifications were marked read (clear the badge).
    void unreadCleared();
    // Jump to a chat. Exactly one of channelId / dmId (or userId for friend
    // requests, which open the Friends window) is set.
    void jumpRequested(const QString& channelId, const QString& dmId);
    void friendRequestClicked();

private:
    ApiClient* m_api = nullptr;
    QListWidget* m_list = nullptr;
    bool m_loaded = false;
};

#endif // NOTIFICATIONCENTERDIALOG_H
