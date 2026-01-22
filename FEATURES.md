# KIRINYAGA UNIVERSE BOT - Feature Backlog

This document outlines potential features and enhancements for the KIRINYAGA UNIVERSE BOT, categorized for clarity. Each feature is marked with its current status.

---

## 1. Core AI Enhancements

*   [ ] **Multi-Modal AI:** Allow AI to process images (charts, diagrams) within PDFs.
*   [ ] **Interactive Q&A:** Users can ask follow-up questions about summaries/explanations.
*   [ ] **Cross-Document AI Search:** AI can find information across multiple PDFs in the drive.
*   [ ] **Language Translation:** Translate PDF content or AI responses to different languages.
*   [ ] **Summarization Levels:** Offer different summary lengths (e.g., brief, detailed, executive).
*   [ ] **Key Concept Extraction:** Automatically identify and list key concepts/terms from documents.
*   [ ] **Citation Generation:** Generate citations for summarized content (e.g., APA, MLA).
*   [ ] **Contextual Recommendations:** AI suggests related documents based on current reading or search history.
*   [ ] **Plagiarism Checker:** Basic check for plagiarism against internal database or public sources.
*   [ ] **Customizable AI Persona:** Allow premium users to choose AI's tone/style (e.g., formal, casual, Socratic).
*   [x] **AI-Generated Quizzes:** Create quizzes from PDF content for self-assessment.
*   [ ] **Content Rephrasing/Paraphrasing:** Help users rephrase sections of text.
*   [ ] **Sentiment Analysis:** Analyze the sentiment of academic papers (e.g., critical, supportive).
*   [ ] **Graph/Chart Interpretation:** AI explains data presented in graphs/charts (if multi-modal is implemented).
*   [ ] **Code Explanation (for programming-related PDFs):** Explain code snippets found in documents.
*   [ ] **Formula/Equation Solver/Explainer:** Interpret and explain mathematical/scientific formulas.
*   [ ] **Glossary/Terminology Builder:** Automatically create a glossary of terms from a document.
*   [ ] **AI-Powered Outline Generation:** Generate an academic outline from a document.
*   [ ] **Automated Tagging/Categorization:** AI tags documents with relevant topics.
*   [ ] **Trend Analysis (across documents):** Identify emerging trends or research gaps.
*   [x] **AI Response Error Logging:** Log detailed AI errors to the console. (implemented)

## 2. Google Drive Integration Improvements

*   [x] **Folder Syncing:** Automatically sync new files from specified Drive folders. (implemented, runs hourly)
*   [x] **Advanced Search Filters:** Filter by date, size, file type, author, or custom tags. (partial: exact match search with double quotes implemented)
*   [x] **Direct File Upload:** Allow users to upload PDFs directly to their linked Drive folder via the bot.
*   [x] **Support for Other Document Types:** Integrate with Docs, Sheets, Slides (convert to PDF for AI processing).
*   [x] **Permissions Management:** Admin can set access permissions for Drive files/folders directly from the bot.
*   [x] **Shared Drives Support:** Integrate with Google Shared Drives.
*   [ ] **File Renaming/Deletion:** Basic file management operations through the bot (admin/owner only).
*   [x] **Link Shortening:** Generate short, trackable links for shared Drive files.
*   [ ] **Drive Activity Monitoring:** Notify users about changes to monitored Drive files.
*   [ ] **Granular File Access Control:** Define which users can access specific files/folders.
*   [x] **File Renaming/Deletion:** Basic file management operations through the bot (admin/owner only). (partial: admin commands `/renamefile` and `/deletefile` implemented)

## 3. User Experience & Personalization

*   [x] **User Profiles:** Store preferences, academic interests, learning styles. (partial: `/profile` command displays user ID, username, and tier)
*   [ ] **Customizable Notifications:** Users can choose what updates to receive (e.g., new file alerts, AI reports).
*   [ ] **Bookmarks & Highlights:** Save important sections within documents for quick access.
*   [ ] **Reading Progress Tracking:** Keep track of how much of a document a user has read.
*   [ ] **Personalized Dashboard (within Telegram):** Quick access to recent files, AI usage, recommendations.
*   [ ] **Dark Mode/Light Mode:** User preference for bot interface.
*   [ ] **Multi-language Support for Bot Interface:** Translate bot commands and messages.
*   [x] **Feedback System:** Users can provide feedback on AI responses or bot functionality. (partial: `/feedback` command sends message to admin)
*   [x] **Tutorial/Onboarding Flow:** Guide new users through bot features. (partial: initial welcome message enhanced)
*   [x] **Saved Search Queries:** Store frequently used search terms for quick recall. (partial: last successful search query saved, and `/mysearches` command added)
*   [ ] **Keyboard Shortcuts (for web app integration):** If a web interface is developed.
*   [ ] **User-Defined Categories/Folders:** Allow users to organize their content within the bot.
*   [x] **Last Read Document Quick Access:** A button to jump back to the last opened PDF. (partial: `fid` of last sent document stored, and `/lastread` command added)
*   [x] **Clear History Command (User):** Allow users to clear their document history. (implemented: `/clearhistory` command)
*   [x] **PDF Page Count Display:** Show the number of pages in a PDF in the caption. (implemented)
*   [x] **Rate Limiting Message Improvement:** Provide a more informative message if a user is rate-limited. (implemented)
*   [x] **User history display improvement:** Improve the display of `history` command by adding more details to each entry (e.g., file ID, a short excerpt if available). (implemented)
*   [ ] **Integration with Academic Tools:** Export summaries/notes to Zotero, Mendeley, Notion.
*   [ ] **Progressive Web App (PWA) Interface:** A web-based interface for richer interaction.

## 4. Admin & Monitoring Tools

*   [x] **Detailed Usage Analytics:** Track downloads, AI requests per user, popular documents, search trends. (partial: unique users and premium users displayed in admin dashboard)
*   [x] **Individual File Download Count:** Track how many times each file is downloaded. (implemented)
*   [ ] **User Management Interface:** View, edit, ban users; change user tiers.
*   [ ] **Content Moderation:** Tools to review user-uploaded content (if applicable).
*   [x] **Broadcast Messages:** Admin can send messages to all or specific users. (partial: `/broadcast` command sends text message to all users)
*   [x] **Custom Welcome Message for Admin:** Admin can set a custom welcome message for new users. (implemented: `/setwelcomemessage` command)
*   [ ] **System Health Dashboard:** Monitor API uptimes, server load, error rates.
*   [ ] **Audit Logs:** Track admin actions and significant bot events.
*   [x] **AI Usage Quota Management:** Fine-tune daily limits for different tiers. (partial: daily AI usage and remaining quota displayed in `/profile` command)
*   [ ] **Scheduled Maintenance Alerts:** Notify users of upcoming downtime.
*   [ ] **API Key Rotation/Management:** Securely manage external API keys.
*   [ ] **Emergency Stop Feature:** Quickly pause bot operations in case of an issue.
*   [x] **Set User Tier (Admin):** Allows admins to change a user's subscription tier. (implemented: `/settier` command)
*   [x] **Admin Get User Info:** Retrieve detailed information about a specific user. (implemented: `/getuserinfo` command)
*   [x] **Admin Command to get file by ID:** Get detailed information about a specific file by its ID. (implemented: `/getfile` command)
*   [x] **Admin can add tags to files:** Admin can add simple tags to files, stored in `db.json`. (implemented: `/addtag` command)
*   [x] **Auto-delete old history entries:** Implement a mechanism to automatically delete history entries older than a specified number of days. (implemented: `/cleanhistory` admin command)
*   [x] **List all users:** Admin can list all registered users with their IDs, usernames, and tiers. (implemented: `/listusers` command)
*   [x] **List popular files:** Admin can list the most popular files based on download count. (implemented: `/listpopular` command)
*   [x] **Set AI chunk size:** Admin can dynamically adjust the AI_CHUNK_SIZE. (implemented: `/setaichunksize` command)
*   [x] **Admin Command to send a specific file to user:** Admin can send a specific file by its ID to a user by ID. (implemented: `/sendfiletouser` command)
*   [x] **Admin Command to display recent feedback:** Admin can display recent feedback received from users. (implemented: `/listfeedback` command)
*   [ ] **Document Approval Workflow:** For curated content uploads.
*   [x] **Feedback Review System:** A dedicated interface for reviewing user feedback.
*   [x] **User Last Interaction Timestamp (Admin):** Store and display the `last_interaction` timestamp for each user in `db.json` and display it in `admin_dashboard`. (implemented: overall bot last interaction shown in admin dashboard)

## 5. Monetization & Subscription Management

*   [ ] **Multiple Subscription Tiers:** (e.g., Basic, Pro, Premium) with varying features/limits.
*   [ ] **Payment Gateway Integration:** Securely process payments (e.g., Stripe, PayPal).
*   [ ] **Subscription Renewal/Cancellation:** Manage recurring payments.
*   [ ] **Free Trial Management:** Offer limited-time free trials for premium features.
*   [ ] **Referral Program:** Reward users for inviting new subscribers.
*   [ ] **Promotional Codes/Discounts:** Offer discounts for subscriptions.
*   [ ] **Usage-Based Billing:** Charge per AI query or per download after a certain free limit.
*   [ ] **Gift Subscriptions:** Allow users to purchase subscriptions for others.
*   [ ] **Invoice Generation:** Automatic invoicing for premium subscriptions.
*   [ ] **Downgrade/Upgrade Management:** Seamlessly change subscription plans.

## 6. Telegram Platform Specific Features

*   [x] **Inline Mode Search:** Allow users to search documents directly in any chat by typing `@botname query`.
*   [ ] **Group Chat Integration:** Bot can be added to groups to assist multiple users.
*   [ ] **Custom Welcome Messages:** Tailored welcome for new users.
*   [ ] **Sticker/GIF Support:** Enhance bot responses with relevant media.
*   [ ] **Voice Message Transcription (for queries):** Convert user voice messages to text for search.
*   [ ] **Rich Media Previews:** More engaging previews for shared documents.
*   [x] **Bot Commands Menu:** Dynamically update the Telegram bot commands menu.
*   [x] **Help Command (User):** Display all available commands. (implemented: `/help` command)
*   [x] **Group Chat Integration:** Bot can be added to groups to assist multiple users. (implemented: bot responds only when mentioned)
*   [x] **User Block/Unblock:** Admin can block/unblock users directly from Telegram. (implemented: `/blockuser` and `/unblockuser` commands)
*   [ ] **User Block/Unblock:** Admin can block/unblock users from Telegram.

## 7. Security & Data Management

*   [ ] **End-to-End Encryption (if feasible and within Telegram's limits):** For sensitive communications.
*   [ ] **Data Anonymization:** Anonymize user data for analytics purposes.
*   [x] **Regular Data Backups:** Implement automated backup solutions for `db.json`. (implemented, runs daily)
*   [ ] **Regular Data Backups:** Implement automated backup solutions for `db.json`.
*   [ ] **GDPR/CCPA Compliance Features:** User data export/deletion requests.
*   [ ] **Threat Detection & Prevention:** Monitor for malicious activity.
*   [ ] **Secure Credential Storage:** Ensure API keys and tokens are stored securely.
*   [ ] **Two-Factor Authentication (for admin):** Enhanced security for administrative access.

## 8. Extensibility & Integrations

*   [ ] **Webhook Support:** Allow other applications to interact with the bot.
*   [ ] **API for Developers:** Expose a public API for third-party integrations.
*   [ ] **Integration with Cloud Storage:** (e.g., Dropbox, OneDrive) beyond Google Drive.
*   [ ] **CRM Integration:** Connect with customer relationship management systems.
*   [ ] **Learning Management System (LMS) Integration:** (e.g., Moodle, Canvas).
*   [ ] **Discord/Slack Integration:** Extend bot functionality to other platforms.
*   [ ] **OpenAI API (alternative):** Allow users to choose between OpenRouter and OpenAI.
*   [ ] **External AI Model Integration:** Support for other AI providers (e.g., Anthropic, Cohere).
*   [ ] **Zotero/Reference Manager Sync:** Sync user libraries with AI.
*   [ ] **GitHub/GitLab Integration:** For code-related documents and explanations.
*   [ ] **I.F.T.T.T. (If This Then That) Integration:** User-defined automation.
*   [ ] **Zapier Integration:** Connect to thousands of web services.
*   [ ] **SaaS Platform Integration:** Integrate with specific academic or business SaaS tools.
*   [ ] **Researcher Profile Linking:** Link to ORCID, ResearchGate profiles.
*   [ ] **Version Control for Documents:** Track changes in documents through Drive history.
*   [ ] **Real-time Collaboration Features:** For shared documents and annotations.
*   [ ] **Augmented Reality (AR) Features (future-gazing):** For interactive learning with physical books.
*   [ ] **Blockchain for Document Verification:** Ensure authenticity of academic resources.
