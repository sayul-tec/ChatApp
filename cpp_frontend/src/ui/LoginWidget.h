#ifndef LOGINWIDGET_H
#define LOGINWIDGET_H

#include <QWidget>
#include <QCheckBox>

class QLineEdit;
class QPushButton;
class QLabel;
class QCheckBox;
class QFrame;

class LoginWidget : public QWidget
{
    Q_OBJECT

public:
    explicit LoginWidget(QWidget *parent = nullptr);

    // "Remember me" checkbox — after a successful 2FA login it stores a
    // device token so this machine skips the 2FA step next time.
    bool rememberMe() const { return m_rememberCheck && m_rememberCheck->isChecked(); }

signals:
    void loginRequested(const QString& username, const QString& password);
    void registerRequested();
    void twoFactorRequested(const QString& code);
    void twoFactorResendRequested();
    void twoFactorCancelled();

public slots:
    void setLoading(bool loading);
    void showError(const QString& error, bool clearCode = true);
    void show2faStep();
    void showEmailStep(const QString& hint, const QString& devCode);
    void updateEmailStep(const QString& hint, const QString& devCode);
    void resetToLogin();

private:
    void submit();
    void showTwoFactorCommon(const QString& subtitle, const QString& hint);
    void updateTrustedHint();

    QLineEdit* m_usernameEdit = nullptr;
    QLineEdit* m_passwordEdit = nullptr;
    QLineEdit* m_codeEdit = nullptr;
    QPushButton* m_loginBtn = nullptr;
    QPushButton* m_registerBtn = nullptr;
    QCheckBox* m_rememberCheck = nullptr;
    QLabel* m_trustedHint = nullptr;
    QLabel* m_errorLabel = nullptr;
    QLabel* m_loadingLabel = nullptr;
    QLabel* m_subtitle = nullptr;
    QLabel* m_tfaTitle = nullptr;
    QLabel* m_tfaHint = nullptr;
    QLabel* m_tfaDevCode = nullptr;
    QPushButton* m_tfaResend = nullptr;
    QFrame* m_tfaPanel = nullptr;
    QWidget* m_footerRow = nullptr;
    bool m_2faMode = false;
    bool m_emailMode = false;
};

#endif // LOGINWIDGET_H
