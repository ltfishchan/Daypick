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
    public static async Task Smoke()
    {
        var lang=new Languages{Choice="zh-Hans"};
        var window=new Shell(Storage.Load(lang),lang);
        var viewport = window.panelViewport;
        async Task WaitForLayout(string phase, Func<bool> ready)
        {
            var timer = System.Diagnostics.Stopwatch.StartNew();
            do
            {
                await Task.Delay(25);
                window.UpdateLayout();
                if (window.IsLoaded && window.IsArrangeValid && viewport.IsVisible &&
                    viewport.IsMeasureValid && viewport.IsArrangeValid && ready())
                {
                    Console.WriteLine($"{phase}: window={window.ActualWidth} viewport={viewport.ActualWidth}");
                    return;
                }
            } while (timer.Elapsed < TimeSpan.FromSeconds(5));
            throw new TimeoutException($"{phase}: window={window.ActualWidth} requested={viewport.Width} actual={viewport.ActualWidth} " +
                $"max={SystemParameters.MaximumWindowTrackWidth} dpi={VisualTreeHelper.GetDpi(window).PixelsPerInchX} " +
                $"left={window.left.Visibility}/{window.left.ActualWidth} right={window.right.Visibility}/{window.right.ActualWidth}");
        }
        window.Show();
        await WaitForLayout("Initial layout", () => window.left.ActualWidth == 244);
        void Check(bool value,string condition)
        {
            if(!value)throw new Exception(condition);
        }
        Check(window.page==0 && window.left.IsVisible && !window.right.IsVisible,"Initial panel visibility");
        Check(Descendants<Border>(window.center).Count(b=>b.Width==256)>=3,"Board columns");
        var card=window.Scope().First();
        window.Inspect(card);
        if (viewport != window)
        {
            await WaitForLayout("Constrained inspector", () => viewport.ActualWidth == SystemParameters.MaximumWindowTrackWidth &&
                viewport.ActualWidth < 1064 && window.left.Visibility == Visibility.Collapsed &&
                window.right.IsVisible && window.right.ActualWidth == 244);
            viewport.Width = 1320;
        }
        bool Wide() => (viewport == window ? viewport.ActualWidth >= 1064 : viewport.ActualWidth == 1320) &&
            window.left.IsVisible && window.right.IsVisible && window.left.ActualWidth == 244 && window.right.ActualWidth == 244;
        await WaitForLayout("Wide inspector", Wide);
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
                Check(window.center.Children.Count == 1 && window.center.Children[0] != previousView &&
                    window.center.Children[0].IsVisible, "Missing or stale page");
            }
        }
        viewport.Width = 950;
        await WaitForLayout("Narrow layout", () => viewport.ActualWidth < 1064 &&
            (viewport == window || viewport.ActualWidth == 950) &&
            window.left.Visibility == Visibility.Collapsed && window.right.ActualWidth == 244);
        Check(window.left.Visibility==Visibility.Collapsed && window.right.IsVisible,"Narrow layout");
        viewport.Width = 1320;
        await WaitForLayout("Wide layout restored", Wide);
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
