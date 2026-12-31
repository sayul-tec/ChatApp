#ifndef ACCOUNTDIALOG_H
#define ACCOUNTDIALOG_H

#include <QDialog>
#include <QJsonArray>

class ApiClient;
class QLabel;
class QLineEdit;
class QPushButton;
class QStackedWidget;
class QVBoxLayout;
class QShowEvent;
class QJsonObject;

class AccountDialog : public QDialog
{
    Q_OBJECT

public:
    explicit AccountDialog(ApiClient* api, const QString& username, QWidget* parent = nullptr);

signals:
    // The user asked to deactivate the account — MainWindow runs the
    // confirmation + 2FA flow (the dialog stays passive).
    void deactivateRequested();

    // The user forgot this very machine — MainWindow drops the saved token.
    void currentDeviceRevoked();

protected:
    void showEvent(QShowEvent* event) override;

private slots:
    void loadStatus();
    void onActionClicked();
    void onEnableTotpClicked();
    void onEnableEmailClicked();
    void onVerifyClicked();
    void onEmailVerifyClicked();
    void onEmailResendClicked();
    void onDisableClicked();
    void onUploadAvatarClicked();

private:
    void setPage(QWidget* page);
    void showError(const QString& message);
    void clearError();
    void refreshBadge();
    void updateEmailPage(const QJsonObject& resp);
    void loadAvatar();
    void loadDevices();
    void rebuildDevices(const QJsonArray& devices);

    ApiClient* m_api = nullptr;
    bool m_enabled = false;
    QString m_method;

    QStackedWidget* m_stack = nullptr;
    QWidget* m_mainPage = nullptr;
    QWidget* m_setupPage = nullptr;
    QWidget* m_emailPage = nullptr;
    QWidget* m_backupPage = nullptr;
    QWidget* m_disablePage = nullptr;

    QLabel* m_badge = nullptr;
    QLabel* m_mainDesc = nullptr;
    QPushButton* m_actionBtn = nullptr;
    QPushButton* m_enableEmailBtn = nullptr;
    QPushButton* m_enableTotpBtn = nullptr;
    QLabel* m_qrLabel = nullptr;
    QLabel* m_secretLabel = nullptr;
    QLineEdit* m_codeEdit = nullptr;
    QLabel* m_emailDesc = nullptr;
    QLabel* m_emailDevCode = nullptr;
    QLineEdit* m_emailCode = nullptr;
    QLabel* m_backupLabel = nullptr;
    QLineEdit* m_disableCode = nullptr;
    QLabel* m_error = nullptr;

    QString m_pendingSecret;
    QLabel* m_avatarPreview = nullptr;
    QString m_currentAvatarUrl;

    // Remembered devices ("remember me")
    QString m_username;
    QString m_trustedToken;
    QVBoxLayout* m_devicesLayout = nullptr;
};

#endif // ACCOUNTDIALOG_H
