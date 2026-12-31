#include "ServerSettingsDialog.h"
#include "../network/ApiClient.h"
#include "../utils/AvatarCache.h"

#include <QVBoxLayout>
#include <QHBoxLayout>
#include <QLineEdit>
#include <QLabel>
#include <QPushButton>
#include <QFileDialog>
#include <QMessageBox>
#include <QFile>
#include <QFileInfo>
#include <QInputDialog>
#include <QJsonObject>

ServerSettingsDialog::ServerSettingsDialog(ApiClient* api, const Server& server, QWidget* parent)
    : QDialog(parent), m_api(api), m_server(server)
{
    setWindowTitle("Server settings — " + server.name);
    setMinimumWidth(440);
    setStyleSheet(R"(
        QDialog { background: #313338; }
        QLabel { color: #b5bac1; font-size: 13px; }
        QLineEdit { background: #1e1f22; border: 1px solid #3a3c42; border-radius: 6px;
                    color: #dbdee1; padding: 8px; font-size: 14px; }
        QPushButton { background: #4e5058; color: white; border: none; border-radius: 6px;
                      padding: 8px 14px; }
        QPushButton:hover { background: #5d6069; }
        QPushButton#primary { background: #5865f2; }
        QPushButton#primary:hover { background: #4752c4; }
        QPushButton#danger { background: #da373c; }
        QPushButton#danger:hover { background: #a12828; }
    )");

    QVBoxLayout* root = new QVBoxLayout(this);

    // Icon row
    QHBoxLayout* iconRow = new QHBoxLayout();
    m_iconPreview = new QLabel();
    m_iconPreview->setFixedSize(64, 64);
    iconRow->addWidget(m_iconPreview);
    QVBoxLayout* iconCol = new QVBoxLayout();
    QPushButton* iconBtn = new QPushButton("Upload icon…");
    connect(iconBtn, &QPushButton::clicked, this, &ServerSettingsDialog::uploadIcon);
    iconCol->addWidget(iconBtn);
    iconCol->addWidget(new QLabel("PNG or JPG, up to 4 MB"));
    iconRow->addLayout(iconCol);
    iconRow->addStretch();
    root->addLayout(iconRow);

    root->addWidget(new QLabel("Server name"));
    m_nameEdit = new QLineEdit(m_server.name);
    m_nameEdit->setMaxLength(100);
    root->addWidget(m_nameEdit);

    root->addWidget(new QLabel("Description"));
    m_descEdit = new QLineEdit(m_server.description);
    m_descEdit->setMaxLength(300);
    root->addWidget(m_descEdit);

    root->addSpacing(6);
    QHBoxLayout* btnRow = new QHBoxLayout();
    QPushButton* saveBtn = new QPushButton("Save changes");
    saveBtn->setObjectName("primary");
    connect(saveBtn, &QPushButton::clicked, this, &ServerSettingsDialog::save);
    btnRow->addWidget(saveBtn);
    btnRow->addStretch();
    QPushButton* deleteBtn = new QPushButton("Delete server");
    deleteBtn->setObjectName("danger");
    connect(deleteBtn, &QPushButton::clicked, this, &ServerSettingsDialog::deleteServer);
    btnRow->addWidget(deleteBtn);
    root->addLayout(btnRow);

    updateIconPreview();
}

void ServerSettingsDialog::updateIconPreview()
{
    if (m_server.iconUrl.isEmpty()) {
        m_iconPreview->setText("🏠");
        m_iconPreview->setStyleSheet("font-size: 40px; background: #1e1f22; border-radius: 32px;");
        m_iconPreview->setAlignment(Qt::AlignCenter);
        return;
    }
    m_iconPreview->setText("");
    m_iconPreview->setStyleSheet("");
    AvatarCache::instance().applyCircle(m_iconPreview, m_server.iconUrl, 64);
}

void ServerSettingsDialog::save()
{
    if (!m_api) return;
    QJsonObject data;
    data["name"] = m_nameEdit->text().trimmed();
    data["description"] = m_descEdit->text().trimmed();
    m_api->updateServer(m_server.id, data, [this](const QJsonObject& resp, const QString& error) {
        if (!error.isEmpty()) {
            QMessageBox::warning(this, "Server settings", error);
            return;
        }
        m_server = Server::fromJson(resp);
        setWindowTitle("Server settings — " + m_server.name);
        emit serverChanged();
        QMessageBox::information(this, "Server settings", "Saved.");
    });
}

void ServerSettingsDialog::uploadIcon()
{
    if (!m_api) return;
    const QString path = QFileDialog::getOpenFileName(this, "Choose a server icon", QString(),
        "Images (*.png *.jpg *.jpeg *.gif *.webp *.bmp)");
    if (path.isEmpty()) return;

    QFile f(path);
    if (!f.open(QIODevice::ReadOnly)) {
        QMessageBox::warning(this, "Server icon", "Could not read that file.");
        return;
    }
    const QByteArray data = f.readAll();
    if (data.size() > 4 * 1024 * 1024) {
        QMessageBox::warning(this, "Server icon", "That file is larger than 4 MB.");
        return;
    }
    const QString fileName = QFileInfo(path).fileName();

    m_api->uploadServerIcon(m_server.id, data, fileName,
        [this](const QJsonObject& resp, const QString& error) {
            if (!error.isEmpty()) {
                QMessageBox::warning(this, "Server icon", error);
                return;
            }
            AvatarCache::instance().invalidate(m_server.iconUrl);
            m_server = Server::fromJson(resp);
            updateIconPreview();
            emit serverChanged();
        });
}

void ServerSettingsDialog::deleteServer()
{
    if (!m_api) return;
    if (QMessageBox::warning(this, "Delete server",
            QString("Delete \"%1\" for everyone?\n\nAll channels and messages in it are removed. "
                    "This cannot be undone.").arg(m_server.name),
            QMessageBox::Yes | QMessageBox::No, QMessageBox::No) != QMessageBox::Yes) {
        return;
    }
    const QString confirm = QInputDialog::getText(this, "Delete server",
        "Type the server name to confirm:", QLineEdit::Normal, QString());
    if (confirm != m_server.name) {
        QMessageBox::information(this, "Delete server", "Name did not match — nothing was deleted.");
        return;
    }
    const QString id = m_server.id;
    m_api->deleteServer(id, [this, id](const QJsonObject&, const QString& error) {
        if (!error.isEmpty()) {
            QMessageBox::warning(this, "Delete server", error);
            return;
        }
        emit serverDeleted(id);
        close();
    });
}
