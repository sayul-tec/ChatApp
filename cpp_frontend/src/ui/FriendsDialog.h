#ifndef FRIENDSDIALOG_H
#define FRIENDSDIALOG_H

#include <QDialog>
#include <QMap>

class ApiClient;
class QListWidget;
class QLineEdit;

// Friends, pending requests and blocked users, all in one window.
class FriendsDialog : public QDialog
{
    Q_OBJECT

public:
    explicit FriendsDialog(ApiClient* api, QWidget* parent = nullptr);

    void refresh();
    // Live presence updates from the socket (dot colors).
    void updatePresence(const QString& userId, const QString& status);

signals:
    // "Message" was clicked: start/open a DM with this user.
    void openDmRequested(const QString& userId);

private:
    void loadFriends();
    void loadRequests();
    void loadBlocked();
    void addFriendFlow();
    static QString statusDot(const QString& status);
    QString dotFor(const QString& userId) const;

    ApiClient* m_api = nullptr;
    QListWidget* m_friendsList = nullptr;
    QListWidget* m_incomingList = nullptr;
    QListWidget* m_outgoingList = nullptr;
    QListWidget* m_blockedList = nullptr;
    QLineEdit* m_addEdit = nullptr;

    QMap<QString, QString> m_presence;     // userId -> status
    QMap<QString, QString> m_friendNames;  // userId -> username
};

#endif // FRIENDSDIALOG_H
