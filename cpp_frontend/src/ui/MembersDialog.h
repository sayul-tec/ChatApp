#ifndef MEMBERSDIALOG_H
#define MEMBERSDIALOG_H

#include <QDialog>
#include <QJsonObject>
#include <QJsonArray>
#include <QMap>

class ApiClient;
class QListWidget;
class QLabel;

// Server member list with roles (👑 owner / 🛡 moderator), live presence dots
// and moderation tools for owners + moderators.
class MembersDialog : public QDialog
{
    Q_OBJECT

public:
    MembersDialog(ApiClient* api, const QString& serverId, const QString& serverName,
                  const QString& ownerId, const QString& currentUserId,
                  QWidget* parent = nullptr);

    // Live presence updates from the main window.
    void updatePresence(const QString& userId, const QString& status);

signals:
    void membershipChanged();  // kick / ban / unban / role change happened

private slots:
    void onMemberMenu(const QPoint& pos);
    void onBanMenu(const QPoint& pos);

private:
    void reload();
    void populateMembers(const QJsonObject& resp);
    void renderMemberRows();
    void populateBans(const QJsonObject& resp);
    void banUser(const QString& userId, const QString& username);
    void setModerator(const QString& userId, const QString& username, bool promote);
    void showError(const QString& message);

    ApiClient* m_api = nullptr;
    QString m_serverId;
    QString m_ownerId;
    QString m_currentUserId;
    bool m_isOwner = false;
    QString m_myRole;
    bool m_canModerate = false;
    QJsonArray m_membersCache;
    QMap<QString, QString> m_presence;  // userId -> status
    QListWidget* m_members = nullptr;
    QListWidget* m_bans = nullptr;
    QLabel* m_bansHeader = nullptr;
    QLabel* m_error = nullptr;
};

#endif // MEMBERSDIALOG_H
