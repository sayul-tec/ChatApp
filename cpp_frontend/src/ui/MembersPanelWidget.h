#ifndef MEMBERSPANELWIDGET_H
#define MEMBERSPANELWIDGET_H

#include <QWidget>
#include <QVector>
#include <QMap>
#include <QJsonArray>

class QVBoxLayout;
class QLineEdit;
class QPushButton;

// The right-hand panel: a Discord-style "Friends" / "Online" sidebar with
// search, ONLINE/OFFLINE sections and a message button on every row.
class MembersPanelWidget : public QWidget
{
    Q_OBJECT

public:
    explicit MembersPanelWidget(QWidget *parent = nullptr);

    // Data feeds (JSON shapes come straight from the backend).
    void setFriends(const QJsonArray& friends);                          // [{id, username, avatar_url, status}]
    void setServerMembers(const QJsonArray& members, const QString& serverId); // [{id, username, role, status}]
    void clearServerContext();
    void clearAll();
    void updatePresence(const QString& userId, const QString& status);
    void setCurrentUserId(const QString& userId) { m_currentUserId = userId; }

signals:
    void messageUserRequested(const QString& userId);

private:
    struct PanelUser {
        QString id;
        QString username;
        QString avatarUrl;
        QString status;
        QString role;
    };

    void setupUI();
    void refreshView();
    QWidget* makeRow(const PanelUser& user);
    QWidget* makeSection(const QString& text);
    QWidget* makeHint(const QString& text);

    QString statusOf(const PanelUser& user) const;
    static bool isOnline(const QString& status);

    QPushButton* m_tabFriends = nullptr;
    QPushButton* m_tabOnline = nullptr;
    QLineEdit* m_search = nullptr;
    QVBoxLayout* m_listLayout = nullptr;

    QVector<PanelUser> m_friends;
    QVector<PanelUser> m_members;
    QMap<QString, QString> m_presence;   // userId -> live status
    QString m_serverId;
    bool m_serverContext = false;
    QString m_currentUserId;
};

#endif // MEMBERSPANELWIDGET_H
