#ifndef SUDODIALOG_H
#define SUDODIALOG_H

#include <QDialog>

class ApiClient;
class QLabel;
class QLineEdit;
class QPushButton;

// Confirms a sensitive action (opening a locked chat, clearing a chat,
// deactivating the account). Confirming once opens a 20-minute window on the
// server, so any second sensitive action inside it goes straight through
// without asking again.
class SudoDialog : public QDialog
{
    Q_OBJECT

public:
    // Runs the whole flow: ask the server which method to use, prompt for it,
    // verify. Returns true when the window is open. The end of the window is
    // written to sudoUntilIso (ISO string) when the server reports it.
    static bool confirm(ApiClient* api, QWidget* parent, const QString& reason,
                        QString* sudoUntilIso = nullptr);

private:
    explicit SudoDialog(ApiClient* api, const QString& reason, QWidget* parent = nullptr);

    void start();
    void submit();
    void showError(const QString& message);
    void applyMethod(const QString& method, const QString& maskedEmail);

    ApiClient* m_api = nullptr;
    QString m_reason;
    QString m_method;
    bool m_pending = false;
    QString m_sudoUntilIso;

    QLabel* m_desc = nullptr;
    QLabel* m_error = nullptr;
    QLineEdit* m_code = nullptr;
    QPushButton* m_okBtn = nullptr;
    QPushButton* m_resendBtn = nullptr;
    QPushButton* m_cancelBtn = nullptr;
};

#endif // SUDODIALOG_H
