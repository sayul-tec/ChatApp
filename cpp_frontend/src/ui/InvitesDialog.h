#ifndef INVITESDIALOG_H
#define INVITESDIALOG_H

#include <QDialog>
#include <QJsonArray>
#include <QJsonObject>

class ApiClient;
class QComboBox;
class QLabel;
class QVBoxLayout;

// Server invite manager: list every code (with creator, uses and expiry),
// create new ones with an optional expiry / use limit, copy, and revoke.
class InvitesDialog : public QDialog
{
    Q_OBJECT

public:
    explicit InvitesDialog(ApiClient* api, const QString& serverId, const QString& serverName,
                           const QString& ownerId, const QString& myUserId,
                           QWidget* parent = nullptr);

private:
    void loadRole();
    void reload();
    void buildRows(const QJsonArray& invites);
    void createInvite();
    void copyCode(const QString& code);
    void revokeInvite(const QString& code);
    void setStatus(const QString& text);
    bool canRevoke(const QJsonObject& invite) const;
    QString describe(const QJsonObject& invite) const;

    ApiClient* m_api = nullptr;
    QString m_serverId;
    QString m_serverName;
    QString m_ownerId;
    QString m_myUserId;
    QString m_myRole;
    QVBoxLayout* m_rowsLayout = nullptr;
    QComboBox* m_expiryCombo = nullptr;
    QComboBox* m_usesCombo = nullptr;
    QLabel* m_status = nullptr;
};

#endif // INVITESDIALOG_H
