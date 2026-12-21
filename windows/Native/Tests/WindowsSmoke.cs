using System.Windows.Automation;
using System.Windows.Controls.Primitives;

namespace Daypick;

// Built only with -p:DaypickSmoke=true. Never read an installed workspace.
sealed partial class Shell
{
    static IEnumerable<T> Descendants<T>(DependencyObject parent) where T:DependencyObject
    {
        for(int i=0;i<VisualTreeHelper.GetChildrenCount(parent);i++)
        {
            var child=VisualTreeHelper.GetChild(parent,i);
            if(child is T item)yield return item;
            foreach(var sub in Descendants<T>(child))yield return sub;
        }
    }
    bool HasPageContent(int expected, string title)
    {
        if (center.Children.Count != 1 || !center.Children[0].IsVisible) return false;
        var buttons = Descendants<Button>(center).Where(b => b.IsVisible);
        var canvases = Descendants<Canvas>(center).Where(c => c.IsVisible);
        return expected switch
        {
            0 => Descendants<Border>(center).Count(b => b.IsVisible && b.Width == 256) >= 3
                 && Descendants<TextBlock>(center).Any(t => t.IsVisible && t.Text == title),
            1 => canvases.Any(c => c.Children.OfType<System.Windows.Shapes.Path>().Any()
                 && c.Children.OfType<Button>().Any(b => AutomationProperties.GetName(b) == title)),
            2 => canvases.Any(c => c.Children.OfType<Button>().Count() == new DateTime(cursor.Year, 12, 31).DayOfYear)
                 && buttons.Any(b => Equals(b.Content, L("执行人"))),
            3 => buttons.Any(b => Equals(b.Content, L("今天")))
                 && Descendants<UniformGrid>(center).Count(g => g.Columns == 7 && g.Children.Count == 7) >= 5
                 && buttons.Any(b => b.Content is TextBlock t && t.Text.EndsWith("  " + title, StringComparison.Ordinal)),
            _ => false
        };
    }

    public static void Smoke()
    {
        var lang=new Languages{Choice="zh-Hans"};
        var window=new Shell(Storage.Load(lang),lang);
        window.Show(); window.UpdateLayout();
        void Check(bool value,string condition)
        {
            if(!value)throw new Exception(condition);
        }
        Check(window.page==0 && window.left.IsVisible && !window.right.IsVisible,"Initial panel visibility");
        Check(Descendants<Border>(window.center).Count(b=>b.Width==256)>=3,"Board columns");
        // Check that a failing button action reaches the test harness even after rendering.
        var fault = new InvalidOperationException("Synthetic render failure");
        var probe = window.Btn("Probe", () => { window.Render(); throw fault; });
        bool propagated = false;
        try { probe.RaiseEvent(new RoutedEventArgs(Button.ClickEvent)); }
        catch (InvalidOperationException ex) when (ReferenceEquals(ex, fault)) { propagated = true; }
        Check(propagated, "Guard swallowed a button failure");
        window.UpdateLayout();
        var card=window.Scope().First(c => c.Deadline == window.cursor.Date);
        Check(window.HasPageContent(0, card.Item.Text("title")), "Seeded board content");
        Check(!window.HasPageContent(1, card.Item.Text("title")), "Board cannot satisfy graph check");
        window.Inspect(card);window.UpdateLayout();
        Check(window.left.ActualWidth==244 && window.right.ActualWidth==244,"Panel dimensions");
        var field=Descendants<TextBox>(window.right).First(t=>t.Text==card.Item.Text("title"));
        field.Text="Native title";
        foreach(var language in new[]{"zh-Hant","en","zh-Hans"})
        {
            lang.Choice=language;window.Render();
            foreach(var page in new[]{1,2,3,0})
            {
                window.UpdateLayout();
                var previousView = window.center.Children[0];
                Descendants<Button>(window.bar).Single(b=>b.ToolTip as string==lang.Get(window.pages[page]))
                    .RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
                window.UpdateLayout();
                Check(window.page==page && window.right.IsVisible,"Shared inspector");
                Check(window.HasPageContent(page, "Native title") && window.center.Children[0] != previousView,
                    $"Missing or stale {language} page {page}");
                Check(Descendants<TextBox>(window.right).Any(t => t.IsVisible && t.Text == "Native title"),
                    $"Missing inspector content on {language} page {page}");
            }
        }
        window.Width=950;window.UpdateLayout();
        Check(window.left.Visibility==Visibility.Collapsed && window.right.IsVisible,"Narrow layout");
        window.Close();
        var restarted=Storage.Load(lang);
        Check(Cards(restarted.Current).Single(c=>c.Id==card.Id).Item.Text("title")=="Native title","Inspector persistence");
        var previous = Obj(new { sessionId = Id(), token = Id(), refreshToken = Id(), user = new { id = 12 } });
        restarted.State["account"] = previous;
        Storage.Save(restarted);
        var next = previous.DeepClone().AsObject();
        next["token"] = Id();
        next["refreshToken"] = Id();
        restarted.State["inProgressEdit"] = true;
        Check(Storage.ReplaceLogin(restarted, previous, next), "DPAPI renewal");
        var saved = Storage.Load(lang);
        Check(GitHub.SameSession(saved.State["account"], next) && saved.State["inProgressEdit"] == null,
            "Only credentials changed on disk");
        Check(!Storage.ReplaceLogin(restarted, previous, next), "Spent credential rejected");
        saved.State.Remove("account");
        Storage.Save(saved);
        Check(!Storage.ReplaceLogin(restarted, next, previous) && Storage.Load(lang).User == null,
            "Logout survives late response");
        Console.WriteLine("PASS Windows layout, four views, language changes, inspector and DPAPI restart");
    }
}
