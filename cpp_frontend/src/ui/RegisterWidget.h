#ifndef REGISTERWIDGET_H
#define REGISTERWIDGET_H

#include <QWidget>

class QLineEdit;
class QPushButton;
class QLabel;

class RegisterWidget : public QWidget
{
    Q_OBJECT

public:
    explicit RegisterWidget(QWidget *parent = nullptr);

signals:
    void registerRequested(const QString& username, const QString& email, const QString& password);
    void backToLogin();

public slots:
    void setLoading(bool loading);
    void showError(const QString& error);

private:
    QLineEdit* m_usernameEdit;
    QLineEdit* m_emailEdit;
    QLineEdit* m_passwordEdit;
    QLineEdit* m_confirmEdit;
    QPushButton* m_registerBtn;
    QLabel* m_errorLabel;
};

#endif