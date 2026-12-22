# How to use it

Button and menu names here are from the English interface. It starts in Ukrainian: switch with UA/EN in the admin header or with Мова (Language) in the app's menu.

## The menu bar app

The newspaper icon shows whether the aggregator is running and today's counters: forwarded, duplicates, filtered. If the server doesn't respond for more than 5 minutes, you get a notification.

| Item | What it does |
|---|---|
| Open admin (⌘O) | the admin window, can go full screen |
| Duplicates | off, test (only flag) or on (hide) |
| Restart the aggregator (⌘R) | restart on the server |
| Server and token… | SSH host and API token |
| Language | Ukrainian or English, for the app and the admin together |
| Theme | admin colors: navy, black, warm gray, graphite, charcoal |
| Open at login | start the app automatically |
| Restart the app (⇧⌘R) | close and reopen the app |
| Quit (⌘Q) | close the app; the aggregator on the server keeps working |

UA/EN in the admin header switches the interface language. English comes from the list of phrases in `app/index.html` (the `window.i18n` block): add every new label there, or it stays in Ukrainian. Channel names and post texts are not translated; names of topics, categories and regions that are in that list are translated only for display. The app's name next to the Apple menu changes language the next time the app starts.

The circles next to UA/EN switch the admin theme, same as Theme in the newspaper menu.

## Topics and sources

- New topic: the field at the bottom left. The aggregator creates a Telegram group and adds the bot to it. To give the group its own picture, click the round photo next to the topic name.
- Assigning a source: pick a topic next to the channel in the list of sources. The channel goes to the archive muted, its new posts are marked as read, and they show up unread in the group.
- Hide / Leave: hide sources you don't need in the list, or leave the channel right away.
- Muted: your technical chats and bots that should only be silenced, not forwarded.

## Duplicates

The right panel of the admin: the mode, topic switches and two sliders with a scale. While you drag, the exact percentage shows above the slider.

| Slider | What it sets | Default |
|---|---|---|
| Similarity | how similar a post must be to count as a duplicate | 80% |
| Similarity within 30 minutes | the same for posts up to 30 minutes apart. Channels retell the same story in their own words, so the threshold is lower here. The buttons under the slider change the number of minutes | 70% |

The second slider matters only when it is lower than the first. Photos are compared separately, by perceptual hash. All duplicates found are in the topic, on the Duplicates tab.

Repeats are searched across all topics: the same story in News and Fun News is a duplicate. The topic switches are under the sliders. A topic switched off is compared only with itself. That suits an air-raid alert topic, so that a similar news story never hides an alert. When the same channel posts the same picture with the same caption again, that is a duplicate too.

Some channels publish the text first and add the picture or video by editing the post a few seconds later. If a post was forwarded without media and the channel added it within 10 minutes, the copy in the group is replaced with a new one that has the media.

Start with Test: everything is forwarded, and similar posts are only flagged. Once you see that the model isn't making mistakes, switch to On.

## Filters

The Filters page on the left.

- Categories. Give a few examples of posts you don't want forwarded (an "All clear" alert, for instance), and similar posts are stopped. A post must share at least one word of five letters or more with the example: without this the model finds any two short phrases similar. Each category has its own threshold, a preview of what it would stop, and Active in topics switches. For example, an Alerts category can catch alerts from news channels without touching the topic where you collect alert channels. The easiest way to add an example is the "🚫 Don't forward this" button on a post in a topic: the post leaves the Telegram group at once and stays in the admin as filtered.
- Locations. Looks for names of cities and regions, no AI. A post is not forwarded if it mentions a place from "Don't forward" and none from "Always let through". This suits air-raid alert channels: "heading for Zaporizhzhia" is stopped, "heading for Kyiv region" passes. Ukrainian names are recognized in any grammatical case, and a place after "з" (from, where something is flying from) doesn't save a post. Under a heading with a region from "Don't forward" ("Черкащина:"), towns from "Always let through" don't count, so Korsun-Shevchenkivskyi, or the Bohuslav near Pavlohrad, isn't confused with its namesake in Kyiv region. The name of the region itself ("на Київщину") still counts there. The starter list (regions, big cities, Kyiv and Kyiv region) can be changed on the Filters page: names, word stems and the topics where the filter is active. The easiest way to add a new village is the "📍 Don't forward · location" button on a post: it shows the names it found in the text.
- Keywords. A post with such a word is not forwarded.
- Ads. Catches posts that lead to other channels, invites, bots and referral links. A signature that a channel puts under every post doesn't count as an ad. Neither do the channel's own bot, a source link in the last line of a story, or long stories without ad words ("реклама", "промокод": ad, promo code). If a channel is definitely not an ad, add it to the exceptions.
  - Ads of shops and cafes need no Telegram link. A post is stopped if it has an offer ("знижка", "у подарунок": discount, as a gift) and at least one more sign: a price, a phone or an address, a call to buy ("замовляй", "бронюй": order, book), or a link with an ad tag. A post over 800 characters needs two more signs, because a news digest can mention a sale in one story and a price in another. Both word lists can be changed in the Ads block, and the start of a word is enough.
  - Giveaways pass, also those that ask you to subscribe to other channels. If you have to buy or donate to take part, it is an ad.

Everything stopped is visible in the topic with the reason. "✅ This matters, forward it" forwards the post and teaches the filter: similar posts are no longer stopped.

## Statistics

The Statistics button in the header, next to Refresh, shows posts from all topics over the last 7 days. The database keeps nothing older, so there is no comparison with past weeks.

The page has five blocks:

1. Overview: how many posts came in, how many passed to the groups, how many the filters stopped and how many were hidden as duplicates.
2. Why filtered: locations (the top five regions, the rest in one line), categories, ads, keywords, and posts removed from the group by hand.
3. Duplicates: how many repeats were hidden and how many of them came from other topics, how many similar posts passed with a label, how many copies were replaced with the photo or video version.
4. The five channels screened out the most, with the share of posts screened out.
5. A chart by day. Hover over a bar to see the exact numbers.

One topic can be counted separately: pick it in "Count a topic separately". Overview then gets a row without that topic and a row for the topic itself, and above blocks two to five there is a switch between all topics, all without this one, and only this one. This helps with a topic such as air-raid alerts, where the filters stop most posts and the overall percentages would be misleading. Click the selected topic again to count everything together.

Posts from muted channels are not counted: the aggregator doesn't read them.
