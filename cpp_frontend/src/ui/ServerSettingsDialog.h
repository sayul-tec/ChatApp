#ifndef SERVERSETTINGSDIALOG_H
#define SERVERSETTINGSDIALOG_H

#include <QDialog>
#include "../models/Server.h"

class ApiClient;
class QLineEdit;
class QLabel;

// Owner controls for a server: name, description, icon, delete.
class ServerSettingsDialog : public QDialog
{
    Q_OBJECT

public:
    explicit ServerSettingsDialog(ApiClient* api, const Server& server, QWidget* parent = nullptr);

signals:
    // Name / description / icon changed — refresh the sidebar.
    void serverChanged();
    // The server was deleted — navigate away from it.
    void serverDeleted(const QString& serverId);

private:
    void save();
    void uploadIcon();
    void deleteServer();
    void updateIconPreview();

    ApiClient* m_api = nullptr;
    Server m_server;
    QLineEdit* m_nameEdit = nullptr;
    QLineEdit* m_descEdit = nullptr;
    QLabel* m_iconPreview = nullptr;
};

#endif // SERVERSETTINGSDIALOG_H
